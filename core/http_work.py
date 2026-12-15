"""Run the same translation, lookup, validation and receipt path live or offline."""
import threading
import time
import chapter_review
import dispatch_state as state
from http_dispatch import Journal
import inline_draft
import memory_pages
import provider_projection
import review_transport
import term_analysis
import translation_fragments
import usage
from store import Conflict,dumps,uid


def execute(store,rid,unit,snapshot,config,scope,translate,submit,*,mode='live',cancel=None,pause=None):
    cancel=cancel or threading.Event()
    pause=pause or threading.Event()
    task=config.get('task','translate')
    journal=Journal(store,rid,task,mode=mode)
    with store.lock:
        job=state.live(store,rid)

    def active():
        if cancel.is_set():
            raise Conflict('工作已取消，先前保存內容仍保留')
        state.live(store,rid)
        if snapshot.get('_series_references') or snapshot.get('_reference_pins'):
            state.check(store,rid,snapshot)

    def artifact(kind,data):
        if mode=='live' or journal.resumed:
            with store.atomic_write():
                active()
                provider_projection.save(store,rid,kind,data)

    def fallback(data):
        # Adapters can also be used without our HTTP transport (e.g. an
        # entirely reused fragment tree). Real attempts meter at receive time.
        if not journal.http_count and mode=='live':
            with store.atomic_write():
                store.db.execute('INSERT INTO model_usage VALUES(?,?,?,?,?,?)',
                  (uid(),job,rid,task,dumps(data),time.time()))

    def checkpoint(key,value=None):
        if value is None:
            while pause.is_set() and not cancel.wait(.2):
                pass
        with store.atomic_write():
            active()
            result=translation_fragments.access(store,scope,rid,key,value)
            if value is not None:
                journal.completed_fragment(key)
            return result

    def access(kind,value):
        def read():
            active()
            chapter_review.verify(store,snapshot)
            if kind=='source':
                return chapter_review.lookup(store,rid,snapshot,value.get('unit_id'),value.get('offset',0))
            if kind=='search':
                return chapter_review.search(store,rid,snapshot,value)
            if kind=='memory':
                return memory_pages.read(store,rid,snapshot,value.get('query'),value.get('offset',0),record=False)
            if kind=='term_occurrences':
                result=term_analysis.occurrences(snapshot,value.get('candidate_id'),value.get('offset',0))
                chapter_review.charge_lookup(store,rid,snapshot,result['charged_chars'])
                return result
            raise ValueError('未知回查工具')
        return journal.operation(kind,value,read)

    def deliver(results):
        def apply():
            active()
            chapter_review.verify(store,snapshot)
            rendered=review_transport.enabled(snapshot)
            if rendered:
                review_transport.deliver_initial(store,rid,snapshot)
            for result in results:
                if isinstance(result,dict) and {'query','json_text','offset','total_chars'}<=result.keys():
                    memory_pages.confirm(store,rid,snapshot,result)
                if rendered:
                    review_transport.deliver_lookup(store,rid,snapshot,result)
        return journal.operation('deliver',results,apply)

    partial=threading.Event()
    options=dict(config,_usage_callback=lambda raw:fallback(usage.normalize(raw)),
                 _artifact_callback=artifact,_fragment_checkpoint=checkpoint,
                 _dispatch_callback=journal,_signals_incomplete=partial.set)
    if task==chapter_review.TASK:
        import context_access
        from review_provider import review_api
        with store.lock:
            context_access.check_snapshot(store,unit['book'],snapshot)
            chapter_review.verify(store,snapshot)
        text=review_api(options,snapshot,access,fallback,cancel,pause,deliver)
    else:
        if snapshot.get('_paragraph_scope'):
            import paragraph_drafts
            with store.lock:
                projected=paragraph_drafts.verified(store.unit(unit['id']),snapshot)
            bound=dict(options,_format_unit=projected,_format_rules=snapshot.get('_machine_name_rules',[]),_format_near={})
        else:
            bound=inline_draft.bind(store,unit,options)
        import tw_conversion
        bound['_tw_pending']=tw_conversion.enabled(config)
        journal.bind_inputs(scope,bound)
        text=translate(bound,snapshot)
    journal.require_consumed()
    if cancel.is_set():
        raise Conflict('工作已取消，未提交晚到結果')
    if task=='translate' and tw_conversion.enabled(config):
        if mode=='live':
            return text
        # Offline recovery must never publish the intermediate or start another model.
        tw_conversion.Chapter(store,None,config,cancel,pause,lambda _:None,None).stage(
            rid,unit,snapshot,lambda:text)
        with store.atomic_write():
            store.db.execute("UPDATE jobs SET state='interrupted',error='簡中稿已保存，請續跑繁中轉換' WHERE id=?",(job,))
        return dict(request=rid,state='partial',reason='簡中稿已保存，請續跑繁中轉換')
    return submit(rid,text,**({'partial_signals':True} if partial.is_set() else {}))
