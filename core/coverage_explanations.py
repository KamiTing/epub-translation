"""Narrow explanations for local cues in one aligned source/target paragraph."""
import re


# Exactly one embedded label in a single sentence. No missing ends, additional
# turns, parentheses, nested quotes, or punctuation inside the label.
_JA_LABEL = re.compile(r'([\w、～ 　]+)『([一-鿿々]{2,}|[ァ-ヺー]{2,})』([\w、～ 　]+)。')
_ZH_LABEL = re.compile(r'([\w、，～ 　]+)「([一-鿿]{2,})」([\w、，～ 　]*)。')


def _shared_glyph(first, second):
    return len(first) == len(second) and any(x == y for x, y in zip(first, second))


def _label(source, target):
    ja = _JA_LABEL.fullmatch(source)
    zh = _ZH_LABEL.fullmatch(target)
    if not ja or not zh:
        return False
    before, word, after = ja.groups()
    left, label, right = zh.groups()
    if not re.search('[一-鿿ぁ-ゖァ-ヺ]', before) or not re.search('[一-鿿]', left):
        return False
    # For a phonetic label, only consider the possessive construction with
    # a corresponding following noun. No spelling or identity is approved.
    phonetic = re.match('[ァ-ヺ]', word)
    if not phonetic and not _shared_glyph(word, label):
        return False
    if re.match('の[一-鿿]{2}', after):
        if re.match('の(?:声|言葉|台詞|返事|一言|叫び|囁き)', after):
            return False
        if re.match('的[一-鿿]{2}', right):
            return _shared_glyph(after[1:3], right[1:3])
        return not phonetic and after[1:3] == right[:2]
    if phonetic:
        return False
    if after.startswith(('と呼ばれても', 'と言われても')):
        return left.endswith(('稱為', '稱作', '叫做', '說是')) and right.startswith(('也', '都'))
    # In an object phrase the verb of perception can precede the possessor.
    return (before.endswith('の') and re.fullmatch('を(?:見|眺め)(?:る|た|ている|ていた)', after) and
            not right and left.endswith('的') and
            any(verb in left for verb in ('看著', '看見', '望著', '注視', '凝視', '觀賞')))


# A degree modifier can be expressed without 只 or 僅. Keep this a closed
# set of paired predicates, never a paragraph-wide exemption for 有點.
_FEELINGS = {
    '照れる': ('害羞', '不好意思'),
    '恥ずかしい': ('害羞', '不好意思'),
    '驚く': ('驚訝', '吃驚'),
    '怖い': ('怕', '害怕'),
}


def _repeated_subject(word, prefix, peers):
    if not word or not prefix:
        return not word and not prefix
    if (len(prefix) < 2 or any(c.isnumeric() for c in prefix) or
            re.search('並非|大家|可能|似乎|好像|應該|大概|恐怕|[我你他她它們非或許每各都皆全幾眾]', prefix)):
        return False
    # Require the same strings in other aligned paragraphs of this exact
    # draft. Different neighbours on both sides guard against a truncated
    # substring of a longer spelling. This does not grant name authority.
    left, right = set(), set()
    for src, dst in peers:
        if re.findall('[ァ-ヺー]+', src).count(word) == 1 and dst.count(prefix) == 1:
            before, _, after = dst.partition(prefix)
            left.add(before[-1:])
            right.add(after[:1])
            if len(left) > 1 and len(right) > 1:
                return True
    return False


def _degree(source, target, peers):
    ja = re.fullmatch(r'(?:ちょっと|少し)だけ([一-鿿ぁ-ゖ]+)([ァ-ヺー]+)?。', source)
    if not ja or ja[1] not in _FEELINGS:
        return False
    zh = re.fullmatch(r'([一-鿿]*?)(?:有點|有一點|有些)([一-鿿]{1,4})。', target)
    if not zh or zh[2] not in _FEELINGS[ja[1]]:
        return False
    # An adnominal Japanese phrase can put the name after the predicate.
    return _repeated_subject(ja[2], zh[1], peers)


def explain(kind, source, target, peers):
    if kind == 'dialogue' and _label(source.strip(), target.strip()):
        return '句內名詞的成對引號由『』改為「」，保留名詞結構'
    if kind == 'condition' and _degree(source.strip(), target.strip(), peers):
        return '輕微程度與情緒詞在同一句中均有對應'
    return None
