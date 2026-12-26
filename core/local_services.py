"""FIFO leases for local weights. Only children started here can be released."""
import contextlib
import errno
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import deque

import basalt_draft
import llama_draft
from model_runtime import runtime_dir
import model_routes
from providers import NoRedirect, ProviderError

PRESETS = {
    name: ('llama_completion', f'http://127.0.0.1:{port}/v1', model)
    for name, (port, model, _, _) in llama_draft.PROFILES.items()
}
PRESETS['qwen4'] = ('basalt_chat', basalt_draft.BASE, basalt_draft.MODEL)


def target(config):
    if config.get('backend') != 'chat':
        return None
    service=model_routes.service_kind(config)
    if not service:
        return None
    # Old untagged dedicated adapters could target a running loopback service
    # without the checkbox. They can never launch, adopt or stop a process.
    model_routes.local_url(config)
    legacy = not any(k in config for k in model_routes.FIELDS)
    if service not in ('basalt','llama_cpp') or (not legacy and config.get('local_only') is not True):
        raise ProviderError('本機服務設定無效，未取得模型使用權。')
    # Keep the same queue key when a local engine switches wire formats.
    engine='basalt_chat' if service=='basalt' else 'llama_completion'
    return engine, config['base_url'].rstrip('/'), config.get('model', '')


def preset(config):
    key = target(config)
    if config.get('local_only') is not True:
        return None
    for name, expected in PRESETS.items():
        if key == expected and (name == 'qwen4' or name == config.get('output_mode')
                                or model_routes.protocol(config)=='openai_chat'):
            return name
    return None


def _get(url, key=''):
    req = urllib.request.Request(url, headers={'Authorization':'Bearer '+key} if key else {})
    try:
        with urllib.request.build_opener(NoRedirect(),urllib.request.ProxyHandler({})).open(req, timeout=1.5) as res:
            data = json.loads(res.read(1024 * 1024))
            if isinstance(data, dict):
                return data
    except urllib.error.HTTPError as error:
        if error.code == 503:
            return {'starting': True}
        raise ProviderError(f'本機端點回應 HTTP {error.code}，無法確認模型身分。') from None
    except urllib.error.URLError as error:
        if isinstance(error.reason, ConnectionRefusedError) or getattr(error.reason, 'errno', None) in (errno.ECONNREFUSED, 10061):
            return None
        raise ProviderError('本機端點沒有回應，未啟動或接管服務。') from None
    except (OSError, ValueError):
        pass
    raise ProviderError('本機端點回應無效，無法確認模型身分。')


def probe(config):
    """GET only. Do not warm up or swap a server's unloaded model."""
    protocol, base, model = target(config)
    url = model_routes.local_url(config)
    if url.hostname=='127.0.0.1' and not _occupied('127.0.0.1',url.port):
        return 'offline', []
    health = _get(base[:-3]+'/health')
    if health is None:
        return 'offline', []
    if health.get('starting'):
        return 'loading', []
    if protocol == 'basalt_chat':
        if health.get('service') != 'basalt' or health.get('model') != model:
            raise ProviderError('現有服務與指定的 Basalt 模型不符，未送出文字。')
        if health.get('loaded') is not True:
            return ('loading' if health.get('loading') else 'idle'), []
    elif health.get('status') != 'ok' or health.get('service') == 'basalt':
        raise ProviderError('現有服務無法確認為指定的 llama.cpp，未送出文字。')
    catalog = _get(base+'/models', config.get('api_key','')) or {}
    if catalog.get('starting'):
        return 'loading', []
    models = [m for m in catalog.get('data', []) if isinstance(m,dict) and isinstance(m.get('id'),str)]
    if not model or model not in {m['id'] for m in models}:
        raise ProviderError('執行中的模型身分與設定不符，請確認服務網址和模型 ID。未停止外部服務。')
    # Raw /completion cannot address a different model on a multi-model server.
    if protocol == 'llama_completion' and len(models) != 1:
        raise ProviderError('此服務提供多個模型，無法確認 /completion 實際使用哪一個。')
    return 'ready', [{'id':m['id'],'name':m['id']} for m in models]


def inspect(config):
    state, models = probe(config)
    notes = {'ready':'已核對運行中的服務與模型 ID，尚未測試輸出。',
             'idle':'服務已開啟但未載入模型，請先在原服務載入。',
             'loading':'原服務正在載入，請稍後再查詢。',
             'offline':('服務未啟動。開始工作或按「啟動並測試」才會載入。' if preset(config) else
                        '自訂端點尚未啟動，請先在原服務啟動指定模型。')}
    return {'status':state,'logged_in':state=='ready','models':models,'message':notes[state]}


def _occupied(address, port):
    # WinSock can delay ECONNREFUSED for longer than the HTTP timeout. A
    # non-listening exclusive bind distinguishes an unused port from a hung server.
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
            if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
                sock.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            sock.bind((address,port))
        return False
    except OSError:
        return True


def _available():
    """Host memory is checked for catastrophic shortage only, never for fitting a model."""
    if os.name != 'nt':
        return None
    import ctypes
    info = (ctypes.c_uint64 * 8)()
    info[0] = ctypes.sizeof(info)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):
        return info[2] // (1024 * 1024)
    return None


def check_start(name):
    port = model_routes.local_url({'base_url':PRESETS[name][1]}).port
    if _occupied('127.0.0.1',port):
        raise ProviderError(f'連接埠 {port} 已有服務，無法安全啟動。未停止原服務。')
    for other, (protocol,base,model) in PRESETS.items():
        if other == name or not _occupied('127.0.0.1',model_routes.local_url({'base_url':base}).port):
            continue
        try:
            health = _get(base[:-3]+'/health') or {}
        except ProviderError:
            continue
        if (health.get('starting') or (health.get('service')=='basalt' and
                (health.get('loaded') or health.get('loading'))) or
                (protocol=='llama_completion' and health.get('status')=='ok')):
            raise ProviderError(f'另一個本機服務正在使用 {base}。請在原程式釋放或改選已啟動的服務。工房不會停止它。')
    available = _available()
    if available is not None and available < 1024:
        raise ProviderError('可用系統記憶體不足 1 GiB，未載入權重。請先釋放資源。')


def launch(root, name):
    check_start(name)
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith(('EPUB_', 'OPENAI_', 'ANTHROPIC_', 'CODEX_'))
           and not any(t in k.upper() for t in ('KEY','TOKEN','SECRET','PASSWORD'))}
    runtime_dir(root).mkdir(parents=True,exist_ok=True)
    return basalt_draft.launch(root,env) if name=='qwen4' else llama_draft.launch(root,name,env)


def _ms(start):
    return round((time.perf_counter()-start)*1000,1)


class Pool:
    def __init__(self, *, ttl=30, timeout=120):
        self.condition = threading.Condition()
        self.queue = deque()
        self.busy = False
        self.child = self.key = self.timer = None
        self.closed = False
        self.ttl, self.timeout = ttl, timeout

    def _check(self, cancel):
        if self.closed or cancel.is_set():
            raise ProviderError('本機模型工作已取消。')

    def _release(self, stats):
        if self.child is None:
            return
        child = self.child
        start = time.perf_counter()
        if child.poll() is None:
            try:
                child.terminate()
                child.wait(timeout=6)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
            except OSError:
                if child.poll() is None:
                    raise ProviderError('工房啟動的模型尚未釋放，請稍後再試。') from None
        stats['release_ms'] += _ms(start)
        self.child = self.key = None

    def _expire(self):
        with self.condition:
            if self.timer is threading.current_thread() and not self.busy:
                self._release({'release_ms':0})

    def _prepare(self, root, config, cancel, stats, notify):
        key = target(config)
        with self.condition:
            if self.child and (self.child.poll() is not None or self.key != key):
                notify('釋放工房啟動的上一個模型')
                self._release(stats)
        self._check(cancel)
        started = time.perf_counter()
        state, models = probe(config)
        stats['service_reused'] = bool(self.child and self.key==key and state=='ready')
        if state == 'ready':
            stats['owner'] = 'workshop' if self.child else 'external'
        elif self.child is None and state == 'offline':
            name = preset(config)
            if not name:
                raise ProviderError('自訂端點未啟動，請先在原服務啟動指定模型。')
            self._check(cancel)
            notify('正在載入本機模型')
            with self.condition:
                self._check(cancel)
                self.child = launch(Path(root), name)
                self.key = key
            stats['owner'] = 'workshop'
        elif self.child is None and state == 'idle':
            raise ProviderError('外部服務尚未載入指定模型，請先在原程式載入。')
        else:
            stats['owner'] = 'workshop' if self.child else 'external'
            notify('等候原服務載入，未重新啟動')
        while state != 'ready':
            self._check(cancel)
            child = self.child
            if child and child.poll() is not None:
                raise ProviderError('本機模型啟動時結束。請檢查可用顯示記憶體、系統記憶體和本機權重。')
            if time.perf_counter()-started >= self.timeout:
                raise ProviderError('本機模型載入逾時，請檢查資源和模型設定。')
            cancel.wait(.2)
            state, models = probe(config)
        self._check(cancel)
        child = self.child
        if child and child.poll() is not None:
            raise ProviderError('工房啟動的服務已退出，未送出文字。')
        stats['verified_model'] = key[2]
        return models

    @contextlib.contextmanager
    def hold(self, root, config, cancel, stats, notify=lambda message:None, *, release=False):
        """One owner from verification through durable receipt, never the database lock."""
        key = target(config)
        if not key:
            yield
            return
        ticket = object()
        started = time.perf_counter()
        stats.update(queue_ms=0,load_ms=0,release_ms=0,first_byte_ms=None,first_token_ms=None)
        with self.condition:
            self.queue.append(ticket)
            try:
                while self.busy or self.queue[0] is not ticket:
                    self._check(cancel)
                    self.condition.wait(.1)
                self._check(cancel)
                if self.timer:
                    self.timer.cancel()
                    self.timer = None
                self.busy = True
            finally:
                self.queue.remove(ticket)
                self.condition.notify_all()
                stats['queue_ms'] = _ms(started)
        loaded = ok = False
        try:
            start = time.perf_counter()
            try:
                self._prepare(root, config, cancel, stats, notify)
                loaded = True
            finally:
                stats['load_ms'] = max(0,round(_ms(start) - stats['release_ms'],1))
            notify('已核對本機模型，處理中')
            yield
            ok = True
        finally:
            with self.condition:
                try:
                    if self.child and (self.closed or not loaded or not ok or cancel.is_set() or (release and not self.queue)):
                        self._release(stats)
                    elif self.child:
                        # The next waiter cancels this timer on acquisition. It may
                        # also cancel itself while still in the queue.
                        self.timer = threading.Timer(self.ttl,self._expire)
                        self.timer.daemon = True
                        self.timer.start()
                finally:
                    stats['total_ms'] = _ms(started)
                    self.busy = False
                    self.condition.notify_all()

    def close(self):
        with self.condition:
            self.closed = True
            if self.timer:
                self.timer.cancel()
            self.condition.notify_all()
            # Daemon workers will not necessarily reach their finally block
            # during application shutdown. This handle only owns our child.
            self._release({'release_ms':0})


pool = Pool()
