"""A closed, static subset of SVG for stand-alone illustrations.

Attribute names and CSS properties are opt-in. Values with a resource grammar
are parsed separately and only permit a local, declared paint server.
"""
import re
from lxml import etree as ET
import epub

SVG = 'http://www.w3.org/2000/svg'
XML = 'http://www.w3.org/XML/1998/namespace'
ELEMENTS = set('svg g defs title desc path line rect circle ellipse polygon polyline text tspan linearGradient radialGradient stop clipPath'.split())
GEOMETRY = set('x y x1 y1 x2 y2 width height rx ry cx cy fx fy r dx dy offset pathLength'.split())
STYLE = set('fill stroke color stop-color opacity fill-opacity stroke-opacity stop-opacity fill-rule clip-rule stroke-linecap stroke-linejoin stroke-width stroke-miterlimit stroke-dashoffset stroke-dasharray font-size font-family font-style font-weight text-anchor visibility display clip-path'.split())
NUM = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
LENGTH = NUM+r'(?:%|em|ex|px|in|cm|mm|pt|pc)?'
ID = r'[a-zA-Z_][\w.-]*'


def _allow(ok):
    if not ok:
        raise epub.EpubError('SVG 含無法確認的圖形、樣式或參照，請換用靜態圖檔或隱藏該圖')


def _paint(key,value,refs):
    if key in ('fill','stroke','color','stop-color','clip-path'):
        local=re.fullmatch(r'url\(#('+ID+r')\)',value)
        if local:
            _allow(key in ('fill','stroke','clip-path'))
            refs.append((key,local[1]))
        elif key=='clip-path':
            _allow(value=='none')
        else:
            _allow(re.fullmatch(r'#[\da-fA-F]{3,8}|[a-zA-Z]+|(?:rgb|rgba|hsl|hsla)\([\d .,/%+-]+\)',value))
    elif key=='font-family':
        _allow(re.fullmatch(r'[\w ,\'"\-]+',value))
    elif key=='stroke-dasharray':
        _allow(value=='none' or all(re.fullmatch(LENGTH,x) for x in re.split(r'[ ,]+',value)))
    else:
        _allow(key in STYLE and re.fullmatch(LENGTH+r'|[a-zA-Z-]+',value))


def validate(raw):
    _allow(len(raw)<=8*1024*1024)
    try:
        root=epub.xml(raw)
    except ET.XMLSyntaxError as error:
        raise epub.EpubError('無法解析 SVG 圖檔，請換用靜態圖片或隱藏該圖') from error
    epub.check_content(root)
    _allow(epub.local(root)=='svg' and not root.xpath('//processing-instruction() | /processing-instruction()'))
    ids={}
    refs=[]
    for i,node in enumerate(root.iter()):
        _allow(i<50000)
        if not isinstance(node.tag,str):
            continue
        tag=epub.local(node)
        _allow(ET.QName(node).namespace in (None,SVG) and tag in ELEMENTS)
        start=len(refs)
        for key,value in node.attrib.items():
            name=ET.QName(key)
            if name.namespace==XML and name.localname in ('space','lang'):
                continue
            _allow(not name.namespace)
            value=value.strip()
            if key=='id':
                _allow(re.fullmatch(ID,value) and value not in ids)
                ids[value]=tag
            elif key=='style':
                for decl in value.split(';'):
                    if not decl.strip():
                        continue
                    prop,sep,val=decl.partition(':')
                    _allow(sep and prop.strip() in STYLE)
                    _paint(prop.strip(),val.strip(),refs)
            elif key in STYLE:
                _paint(key,value,refs)
            elif key in GEOMETRY:
                _allow(re.fullmatch(LENGTH,value))
            elif key in ('points','viewBox'):
                _allow(re.fullmatch(r'[0-9eE.,\s+-]+',value))
            elif key=='d':
                _allow(re.fullmatch(r'[0-9eEMmLlHhVvCcSsQqTtAaZz.,\s+-]+',value))
            elif key in ('transform','gradientTransform'):
                _allow(re.fullmatch(r'(?:(?:matrix|translate|scale|rotate|skewX|skewY)\([0-9eE.,\s+-]+\)[\s,]*)+',value))
            elif key in ('version','preserveAspectRatio','gradientUnits','clipPathUnits','spreadMethod','role','aria-hidden'):
                _allow(re.fullmatch(r'[\w. -]+',value))
            else:
                _allow(False)
        # A clip path may not reference itself, directly or through nested content.
        if any(key=='clip-path' for key,_ in refs[start:]):
            _allow(tag!='clipPath' and not any(epub.local(p)=='clipPath' for p in node.iterancestors()))
    for key,target in refs:
        _allow(ids.get(target) in (('clipPath',) if key=='clip-path' else ('linearGradient','radialGradient')))
    return raw
