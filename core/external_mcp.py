"""Short-lived request tickets for an external stdio MCP client; no admin token."""
import json,os,pathlib,time

def remove_ticket(path):
    # Windows readers may briefly deny delete sharing. Never retry model work.
    for attempt in range(10):
        try:path.unlink(missing_ok=True);return
        except OSError as error:
            if getattr(error,'winerror',None) not in (32,33) or attempt==9:raise
            time.sleep(.02*(attempt+1))

def wait_for_result(directory,base,token,rid,task,stage,cancel,receipt,timeout=1200):
    directory=pathlib.Path(directory);directory.mkdir(parents=True,exist_ok=True)
    path=directory/(rid+'.json');temporary=directory/(rid+'.tmp')
    ticket={'request_id':rid,'task':task,'stage':stage,'url':base,'token':token,'expires':time.time()+timeout}
    try:
        temporary.write_text(json.dumps(ticket),encoding='utf8');os.replace(temporary,path)
        deadline=time.monotonic()+timeout
        while not cancel.is_set():
            if receipt():return
            if time.monotonic()>=deadline:raise ValueError('等待外部 MCP 提交逾時；請在 Antigravity 領取任務後續跑')
            cancel.wait(.2)
    finally:
        remove_ticket(path);remove_ticket(temporary)

def tickets(directory):
    result=[]
    for path in pathlib.Path(directory).glob('*.json'):
        try:
            value=json.loads(path.read_text(encoding='utf8'))
            if value['expires']>time.time() and path.stem==value['request_id']:result.append(value)
        except (OSError,ValueError,KeyError,TypeError):continue
    return result
