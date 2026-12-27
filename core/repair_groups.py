"""Locate archived edits and objections. A location is never a semantic approval."""
import json

import chapter_review
import check_fragments
import check_targets
import epub
import review_alignment
import segmentation
import understanding
from store import Conflict


def _quote(source, evidence, key):
    if not isinstance(evidence, dict):
        raise Conflict('缺少本區塊原文證據')
    text = evidence.get('quote')
    if evidence.get('unit_id') != key or not isinstance(text, str) or not text.strip():
        raise Conflict('缺少本區塊原文證據')
    start = evidence.get('start_cp', source.find(text))
    if (type(start) is not int or start < 0 or not source.startswith(text, start)
            or 'start_cp' not in evidence and start != source.rfind(text)):
        raise Conflict('引句未能唯一對回原文')
    return start, start + len(text)


def _groups(unit, source, draft, candidate, votes, dependent):
    key = unit['id']
    original = draft['editable_translation']
    proposed = candidate['text']
    manifest = review_alignment.manifest(unit, original)
    saved = source.get('part_alignment', {})
    if (not manifest or not isinstance(saved, dict) or not saved.get('spans')
            or saved.get('version') not in ('adapter_alignment.v1','epub_part_alignment.v1')
            or source['text'] != understanding.plain(unit)
            or source['source_sha256'] != unit['source_sha256']
            or any(saved.get(k) != manifest[k] for k in ('unit_id', 'source_hash', 'draft_hash'))):
        raise Conflict('原文、初稿或對齊依據不符')
    epub.validate_text(unit, original)
    epub.validate_text(unit, proposed)
    evidence = {}
    for stage, text in (('audit', proposed), ('recheck', original)):
        vote = votes.get(stage, {})
        if (vote.get('verdict') != 'rejected' or not vote.get('target_version')
                or not check_targets.matches(vote, stage, 'unit:'+key, text, unit['source_sha256'])
                or vote.get('needed_source_ids') or vote.get('fragment_decisions') or vote.get('omissions')):
            raise Conflict('缺少候選與原稿各自的完整退回判定')
        evidence[stage] = _quote(source['text'], vote['evidence'], key)
    edits = check_fragments.candidate_edits(original, proposed, candidate)
    if not edits:
        raise Conflict('無法由原始修改位置重建完整候選')
    patches = candidate['finding']['patches']
    changes = {}
    starts = candidate.get('patch_positions') or [original.index(p['before']) for p in patches]
    for patch, start in zip(patches, starts, strict=True):
        old, new = patch['before'], patch['after']
        if (patch['unit_id'] != key or old == new or not new.strip()
                or any(t in old or t in new for t in ('[[', ']]', '\r', '\n'))):
            raise Conflict('修改跨段或含格式標記')
        position = _quote(source['text'], dict(quote=patch['evidence'], unit_id=key), key)
        if position in changes:
            raise Conflict('多處修改共用同一引句')
        changes[position] = (start, start+len(old), new)
    first, second = evidence['audit'], evidence['recheck']
    groups = []
    before = segmentation.split_parts(unit, original)
    after = segmentation.split_parts(unit, proposed)
    for i, span in enumerate(manifest['spans']):
        a, b = span['editable_cp']
        edits_here = [(l, r, t) for l, r, t in edits if a <= l < r <= b]
        if not edits_here:
            continue
        left, right = span['source_cp']
        quoted = sorted((l, r) for l, r in changes if left <= l < r <= right)
        if (sorted(changes[q] for q in quoted) != edits_here
                or any(x[1] > y[0] for x, y in zip(quoted, quoted[1:]))):
            raise Conflict('修改位置與原文證據未對齊')
        if dependent:
            state, reason = 'hold', '有相依主張或待定位問題，整段待確認'
        elif first[0] < right and first[1] > left:
            state, reason = 'hold', '首查引句涵蓋此段，保留原稿待確認'
        elif second[0] < right and second[1] > left:
            state, reason = 'review', '複查指出原稿疑點，候選修正仍需核對'
        else:
            state, reason = 'keep', '兩次引句都未指出此段，維持原稿'
        groups.append(dict(part=i+1, state=state, reason=reason, before=before[i], after=after[i],
                           source_cp=[left, right], evidence_cp=quoted, editable_cp=[a, b]))
    if (len(changes) != sum(len(g['evidence_cp']) for g in groups)
            or not any(g['state'] == 'hold' for g in groups)):
        raise Conflict('退回原因或修改範圍無法安全拆分')
    return groups


def archived(store, row):
    """Group actual changes from one chapter. Retain the full candidate on any ambiguity."""
    votes = {}
    for stage in ('audit', 'recheck'):
        for vote in (row.get(stage) or {}).get('decisions', []):
            if vote['id'].startswith('unit:'):
                votes.setdefault(vote['id'][5:], {})[stage] = vote
    rejected = {k for k, v in votes.items() if v.get('audit', {}).get('verdict') == 'rejected'}
    if not rejected:
        return {}
    review = store.db.execute("""SELECT r.snapshot,r.data FROM chapter_reviews r
        JOIN book_pipelines b ON b.id=? AND b.book=r.book
        JOIN pipeline_chapters p ON p.run=b.id AND p.chapter=? AND p.review=r.id
        WHERE r.id=?""", (row['run'], row['chapter'], row['review'])).fetchone()
    if not review:
        return {}
    snap, data = json.loads(review['snapshot']), json.loads(review['data'])
    drafts = chapter_review.units(snap)
    dependent = {d['unit_id'] for d in data.get('text_dependencies', [])}
    dependent.update(i['unit_id'] for i in data.get('issues', []) if i.get('needs_position'))
    result = {}
    for candidate in data.get('candidates', []):
        key = candidate['unit_id']
        if key not in rejected or key not in drafts:
            continue
        try:
            groups = _groups(store.unit(key), snap['_sources'][key], drafts[key], candidate,
                             votes[key], key in dependent)
        except Conflict as exc:
            result[key] = dict(group_reason=str(exc)+'，保留完整候選，整段待確認。')
        except (KeyError, TypeError, ValueError, AttributeError, epub.EpubError):
            result[key] = dict(group_reason='缺少可核實的修改紀錄，保留完整候選，整段待確認。')
        else:
            result[key] = dict(groups=groups)
    return result
