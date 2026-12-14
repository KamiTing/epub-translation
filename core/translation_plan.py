"""Shared draft policy for preview and execution; human work is always protected."""
def policy(config):
    value=config.get('draft_policy','reuse')
    if value not in ('reuse','reunderstand','retranslate'):raise ValueError('已有譯稿處理方式無效')
    return value

def plan(store,ids,config,run=None,*,inputs=None):
    mode=policy(config);result={'translate':[],'reuse':[],'protected':[]}
    for id in ids:
        u=inputs.units[id] if inputs else store.unit(id)
        import finalization
        state=inputs.status(id) if inputs else finalization.status(store,u)
        draft=id in inputs.drafts if inputs else store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(id,)).fetchone()
        if state['state'] in ('finalized','stale') or u['locked'] or draft:
            result['protected'].append(id);continue
        completed=run and store.db.execute("SELECT 1 FROM revisions v JOIN requests r ON r.id=v.request JOIN jobs j ON j.id=r.job WHERE v.unit=? AND json_extract(j.config,'$._pipeline_id')=? AND json_extract(j.config,'$._pipeline_stage')='translate' AND r.receipt IS NOT NULL",(id,run)).fetchone()
        result['reuse' if completed or (mode!='retranslate' and u['selected']) else 'translate'].append(id)
    return result
