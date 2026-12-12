"""B01 offline acceptance. No network, saved work library, source excerpts or models needed."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys
import tempfile
from unittest.mock import patch


class Identity:
    """Preserve Japanese verbatim so every changed character is a test failure."""
    def __init__(self, *_):
        pass

    @staticmethod
    def convert(text):
        return text


def publication(data):
    """Compare real readable paragraphs, ruby bases, styles and image positions in order."""
    import epub
    import series_source as ss
    resources=epub.container(data,lazy=True)
    try:
        _,_,_,spine=ss.package(resources)
        for item in spine:
            path=item['path']
            _,body=ss.content(resources,path)
            readings=[]
            notes=[]
            layout=[]
            page=[]
            def visit(node):
                tag=epub.local(node)
                if tag=='rt':
                    readings.append(ss.text(node))
                if tag=='ruby':
                    notes.append((ss.text(node),''.join(ss.text(c) for c in node.iter() if epub.local(c)=='rt')))
                if not tag or tag in ss.SKIP_TEXT:
                    return
                if tag in ('img','image'):
                    href=node.get('src') or node.get('{http://www.w3.org/1999/xlink}href')
                    layout.append((tag,len(page),resources[epub.resolve(path,href)]))
                if tag in ('ruby','rb','em','i','b','strong','a','br','span','p','h1','h2','h3','h4'):
                    layout.append((tag,len(page),ss.text(node),node.get('href')))
                if node.text:
                    page.extend(node.text)
                for child in node:
                    visit(child)
                    if child.tail:
                        page.extend(child.tail)
            visit(body)
            yield ''.join(page),layout,readings,notes
    finally:
        resources.close()


def verify(book,scan):
    import epub
    import inline_groups
    import manuscript
    import providers
    import segmentation
    from series_workshop import layout_settings
    count=Counter()
    settings=layout_settings(scan,{})
    targets=defaultdict(dict)
    observed=[]
    ruby_tag=re.compile(r'^</?(?:[\w.-]+:)?(?:ruby|rb|rp|rt|rtc)(?=[\s/>])',re.I)
    modes=('sakura','galtransl')
    runs={mode:Counter() for mode in modes}

    def exercise(unit,mode):
        source=unit['source_text']
        trace=runs[mode]
        def echo(base,route,payload,*_,**__):
            assert route=='completion' and base=='http://127.0.0.1:8098'
            prompt=payload['prompt']
            assert not segmentation.MARKER.search(prompt) and '<rt' not in prompt.lower()
            delimiter='正文：\n' if mode=='galtransl' else '将下面的日文文本翻译成中文：'
            text=prompt.split(delimiter,1)[1].split('<|im_end|>',1)[0]
            trace['offline_batches']+=1
            trace['multiline_batches']+=int('\n' in text)
            trace['lines']+=len(text.splitlines())
            trace['short_lines']+=sum(len(line.strip())<=5 for line in text.splitlines())
            return dict(content=text,stop=True)
        def capture(kind,data):
            if kind=='aligned_output':
                record=data['inline']
                trace['groups']+=len(record['groups'])
                trace['local_retries']+=len(record['local_retries'])
                for note in record['annotations']:
                    assert note['cp']==note['draft_cp']
                    trace['verified_ruby']+=1
                    trace['special_readings']+=int(note['check'])
                    trace['emphasis']+=int(note['emphasis'])
        config=dict(base_url='http://127.0.0.1:8098/v1',model='offline',local_only=True,backend='chat',
                    output_mode=mode,_format_unit=unit,_artifact_callback=capture)
        assignment=dict(source_language='ja',unit_id=unit['id'],source_text=source,
                        source_revision=unit.get('book'),source_sha256=unit['source_sha256'],
                        segmentation=dict(boundary_tokens=unit.get('boundaries',[])))
        with patch.object(providers,'api_call',new=echo):
            result=providers.translate_api(config,assignment)
        assert result==source, (mode,unit['ordinal'])
        epub.validate_text(unit,result)
        trace['identical_roundtrips']+=1
        return result

    def chapter(items):
        count['chapters']+=1
        for unit in items:
            count['units']+=1
            source=unit['source_text']
            tokens=set(segmentation.MARKER.findall(source))-set(unit.get('boundaries',[]))
            if not tokens:
                continue
            count['affected']+=1
            count['ruby_only']+=int(all(ruby_tag.match(unit['mapping'][t]) for t in tokens))
            old=[s.strip() for s in re.split(r'\r\n|\r|\n',segmentation.MARKER.sub('\n',source)) if s.strip()]
            count['old_lines']+=len(old)
            count['old_short']+=sum(len(s)<=5 for s in old)
            plan=inline_groups.plan(unit)
            count['joined_lines']+=len(plan.lines)
            count['joined_short']+=sum(len(line.text)<=5 for line in plan.lines)
            count['ruby']+=len(plan.annotations)
            observed.extend((note['base'],note['reading']) for note in plan.annotations)
            for mode in modes:
                result=exercise(unit,mode)
            for part,text in zip(unit.get('parts') or [unit],segmentation.split_parts(unit,result),strict=True):
                assert part['node'] not in targets[part['resource']]
                targets[part['resource']][part['node']]=(part,text,False)
                count['written_paragraphs']+=1

    with manuscript.open_book(book,scan) as db,patch('opencc.OpenCC',new=Identity):
        manuscript.compile_units(db,'a'*32,scan,settings,chapter)
    assert count['affected'] and count['ruby']
    for stats in runs.values():
        assert stats['identical_roundtrips']==count['affected']
        assert stats['verified_ruby']==count['ruby']
        assert stats['multiline_batches'] and not stats['local_retries']
    original,_=manuscript.render(book,scan,settings,'B01','1'*32)
    draft,_=manuscript.render(book,scan,dict(settings,language='zh-Hant'),'B01','2'*32,targets)
    assert not any(targets.values())
    def anchors(page):
        # Source files and normalized editions may have different layout whitespace.
        # Compare actual text and bytes at each ruby or picture, never ZIP metadata.
        text,layout,readings,_=page
        anchors=[]
        for item in layout:
            if item[0] in ('ruby','img','image'):
                anchors.append((item[0],len(''.join(text[:item[1]].split())),item[2]))
        return anchors,readings
    base_readings=[]
    for original_page,before,after in zip(publication(book.read_bytes()),publication(original),publication(draft),strict=True):
        source=anchors(original_page)
        assert source==anchors(before), ('source anchors',count['pages']+1)
        base_readings.extend(original_page[3])
        count['source_anchors']+=len(source[0])
        assert before[:2]==after[:2], ('render',count['pages']+1)
        count['pages']+=1
        count['original_rt']+=len(before[2])
        dots=[s for s in original_page[2] if re.fullmatch(r'[・･﹅﹆·•●◦○]+',s.strip())]
        assert after[2]==dots, ('translated annotations',count['pages'])
        count['translated_rt']+=len(after[2])
        count['source_emphasis']+=len(dots)
        count['source_pronunciations']+=len(original_page[2])-len(dots)
        count['images']+=sum(item[0] in ('img','image') for item in before[1])
        count['ruby_nodes']+=sum(item[0]=='ruby' for item in before[1])
        assert not segmentation.MARKER.search(after[0])
    assert observed==base_readings, 'Ruby base or reading does not match original EPUB order'
    assert count['ruby_nodes']==count['ruby']
    assert count['original_rt'] and count['translated_rt']==count['source_emphasis']
    assert all(r['emphasis']==count['source_emphasis'] for r in runs.values())
    return dict(comparison=dict(count),adapters={k:dict(r) for k,r in runs.items()})


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--demo',type=Path,default=Path.cwd())
    parser.add_argument('books',nargs='+',type=Path)
    args=parser.parse_args()
    if not __debug__:
        raise RuntimeError('Run without -O to enable assertions')
    sys.path.insert(0,str(args.demo.resolve()/'core'))
    import manuscript
    with tempfile.TemporaryDirectory() as tmp:
        results=[]
        for i,source in enumerate(args.books):
            book=Path(tmp)/f'{i}.epub'
            book.write_bytes(source.read_bytes())
            scan=manuscript.build(manuscript.filename(book),book.read_bytes())
            results.append(verify(book,scan))
        print(json.dumps(results,indent=2,ensure_ascii=False))


if __name__=='__main__':
    main()
