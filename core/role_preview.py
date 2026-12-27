"""Describe the same bounded preview that the desktop renders. Never grants access."""

LABELS = {
    'preread': ('原文預讀', '只讀原文。略過初稿、譯名、前章摘要與參考譯例。'),
    'sakura': ('Sakura 初譯', '只取當片正文、適用指示、精簡對應和逐處指定。略過引句、前章摘要和人物圖譜。'),
    'plain': ('純文字初譯', '純文字轉接不附系列引句。'),
    'convert': ('本機轉繁', '只保護當次中文對應與格式。略過日文推測、前情及引句。'),
    'translate': ('初譯與精譯主稿', '引用短例需要另行授權，譯例只作參考。'),
    'understand': ('長篇理解', '讀取目前初稿與原文。前情限已揭露範圍，新觀察仍須核准。'),
    'audit': ('獨立審核', '比對當次受驗稿與原文。略過舊判決、產稿理由與整份系列記憶。'),
    'repair': ('局部修正', '只允許改指定問題或區間，鄰段只讀。未指定問題前僅能試算。'),
    'recheck': ('複查', '核對待採版本的改動和必要證據，另一版的通過紀錄不沿用。'),
}


def classify(stage, config, language):
    if stage != 'translate':
        return stage
    if config.get('backend') == 'convert' or language in ('zh-Hans', 'zh-Hant'):
        return 'convert'
    mode = config.get('output_mode')
    if mode == 'sakura':
        return 'sakura'
    return 'plain' if mode in ('plain','galtransl') else 'translate'


def describe(role, permissions, first, selected, references, blocked, skipped, series_terms):
    label, note = LABELS[role]
    if role == 'sakura':
        permissions['read'] = '片內原文、核准的精簡對應、當處指定與適用指示'
    elif role == 'convert':
        permissions.update(read='本次中文與需保護的對應', volume_note=None, prior_chapters=0)
    if role == 'plain':
        permissions['read'] = '待譯正文、核准對應與適用指示'
    if role in ('sakura','plain'):
        permissions['prior_chapters'] = 0
    reasons = list(references.get('omissions', []))
    if skipped:
        reasons.append(f'首批容量不足，略過 {skipped} 筆前情。')
    if role in ('understand','translate'):
        if references['mode'] != 'examples':
            reasons.append('本書未開放譯例。')
        elif not references['channel']:
            reasons.append('目前的通道不接收譯例。')
        elif not references['items']:
            reasons.append('沒有同時符合授權、原詞、版本及整段可見範圍的譯例。')
        else:
            omitted = sum(not row.get('in_budget') for row in references['items'])
            if omitted:
                reasons.append(f'首批容量不足，略過 {omitted} 筆譯例。')
    if role in ('audit','recheck','repair') and not any('candidate' in t for t in selected):
        reasons.append('沒有可安全對照的同版候選，未借用其他版本。')
    if role in ('sakura','plain','convert','translate') and not series_terms:
        reasons.append('本次範圍未取用跨卷對應，可到「卷內搜尋與引用」查閱原因。')
    return dict(role=role,label=label,policy=note,omissions=reasons,blocked=bool(blocked),
                targets=len(selected), drafts=sum('draft' in t for t in selected),
                candidates=sum('candidate' in t for t in selected), series_terms=series_terms,
                examples=len(first.get('prior_examples',{}).get('items',[])),dispatched=False)
