"""Identity-scoped alias dependencies, with legacy snapshot compatibility."""
def alias_claim(facts,alias):
    if 'alias_bindings' in facts:
        rows=[r for r in facts['alias_bindings'] if r['entity_id']==alias['entity_id'] and r['source']==alias['source']]
        return rows[0]['claim_ref'] if len(rows)==1 else None
    return facts.get('alias_claims',{}).get(alias['source'])
