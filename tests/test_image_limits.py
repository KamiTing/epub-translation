"""0.27.1 – offline resource limits and unchanged-book image reads."""
import base64
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from test_reader_images import image_book,PNG
from test_series_workshop import fixture,IMAGE
import epub
import raster_limits
import reader
import series_source
import series_workshop
import standard_epub
from store import uid


def replace_images(data,edit):
    buf=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src,zipfile.ZipFile(buf,'w') as dst:
        for node in src.infolist():
            name,raw=edit(node.filename,src.read(node))
            dst.writestr(name,raw)
    return buf.getvalue()


def svg_book(svg):
    def swap(name,raw):
        if name=='art.png':return 'art.svg',svg
        return name,raw.replace(b'art.png',b'art.svg').replace(b'image/png',b'image/svg+xml')
    return replace_images(fixture(),swap)


def export(data):
    source=series_source.scan(data)
    layout=series_workshop.layout_settings(source,{})
    return standard_epub.export(data,source,layout,'合成測試',uid())


class Resources(unittest.TestCase):
    def test_raster_limits_before_preview_and_export(self):
        data=fixture()
        self.assertEqual(raster_limits.inspect(IMAGE),('image/png',[1,1]))
        self.assertEqual(raster_limits._size(8192,4096),(8192,4096))
        for size in [(0,2),(8193,1),(1,8193),(8192,8192),(1,1,121),(2048,2048,17)]:
            self.assertRaises(epub.EpubError,raster_limits._size,*size)
        # Test the real paths with a reduced limit and an ordinary tiny illustration.
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'example.epub'
            path.write_bytes(data)
            with patch.object(raster_limits,'MAX_PIXELS',0):
                scan=series_source.scan(data)
                image=scan['images'][0]
                self.assertIn('超限',image['image_warning'])
                self.assertRaises(epub.EpubError,series_workshop.Workshop.image_from,None,path,scan,image['id'])
                self.assertRaises(epub.EpubError,reader.image_data,data,'art.png')
                self.assertRaises(epub.EpubError,export,data)
            self.assertEqual(path.read_bytes(),data)
        compiled,audit=export(data)
        with patch.object(raster_limits,'MAX_EDGE',0):
            self.assertRaises(epub.EpubError,standard_epub.verify,compiled,audit['source_documents'],audit['illustrations'])
        self.assertIn(base64.b64encode(IMAGE).decode(),reader.image_data(data,'art.png')['data_url'])

    def test_small_frames_and_incomplete_headers(self):
        gif=base64.b64decode('R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==')
        frame=gif[gif.index(b','):-1]
        two=gif[:-1]+frame+b';'
        self.assertEqual(raster_limits.inspect(two),('image/gif',[1,1]))
        with patch.object(raster_limits,'MAX_FRAMES',1):
            self.assertRaises(epub.EpubError,raster_limits.inspect,two)
        webp=base64.b64decode('UklGRhoAAABXRUJQVlA4TA0AAAAvAAAAEAcQERGIiP4HAA==')
        self.assertEqual(raster_limits.inspect(webp),('image/webp',[1,1]))
        for raw in [gif[:-2],PNG[:24],webp[:13],b'\xff\xd8\xff']:
            self.assertRaises(epub.EpubError,raster_limits.inspect,raw)
        with patch.object(raster_limits,'DISPLAY_BYTES',10):
            self.assertRaises(epub.EpubError,reader.image_data,image_book(),'OEBPS/images/picture.png')

    def test_additional_header_types_and_frame_caps(self):
        import struct,zlib
        # Header-only JPEG dimension probe (APP0 followed by progressive SOF).
        jpeg=b'\xff\xd8\xff\xe0\x00\x04\x00\x00\xff\xc2\x00\x0b\x08\x00\x10\x00\x20\x01\x01\x11\x00'
        self.assertEqual(raster_limits.inspect(jpeg),('image/jpeg',[32,16]))
        def chunk(t,d):
            return struct.pack('>I',len(d))+t+d+struct.pack('>I',zlib.crc32(t+d))
        def control(i):
            return chunk(b'fcTL',struct.pack('>IIIIIHHBB',i,1,1,0,0,1,10,0,0))
        animation=(PNG[:33]+chunk(b'acTL',struct.pack('>II',2,0))+control(0)+PNG[33:-12]+
                   control(1)+chunk(b'fdAT',struct.pack('>I',2)+PNG[41:-16])+PNG[-12:])
        def little(t,d):
            return t+struct.pack('<I',len(d))+d+b'\0'*(len(d)%2)
        webp=base64.b64decode('UklGRhoAAABXRUJQVlA4TA0AAAAvAAAAEAcQERGIiP4HAA==')
        frames=(little(b'VP8X',b'\2'+bytes(9))+little(b'ANIM',bytes(6))+
                little(b'ANMF',bytes(16)+webp[12:])*2)
        motion=little(b'RIFF',b'WEBP'+frames)
        for data in (animation,motion):
            self.assertEqual(raster_limits.inspect(data)[1],[1,1])
            with patch.object(raster_limits,'MAX_FRAMES',1):
                self.assertRaises(epub.EpubError,raster_limits.inspect,data)
        with patch.object(raster_limits,'MAX_EDGE',31):
            self.assertRaises(epub.EpubError,raster_limits.inspect,jpeg)

    def test_svg_static_gradient_and_unsupported_style(self):
        valid=(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 30"><defs>'
               b'<linearGradient id="sky"><stop offset="0%" stop-color="#fff"/></linearGradient>'
               b'</defs><path d="M0,0 L10,20" style="fill:url(#sky); stroke:gray;"/></svg>')
        self.assertEqual(standard_epub.svg_asset(valid),valid)
        compiled,audit=export(svg_book(valid))
        self.assertEqual(len(audit['illustrations']),2)
        for other in [b'<svg><path>',b'<svg><clipPath id="a"><path clip-path="url(#a)"/></clipPath></svg>',
                      valid.replace(b'#sky',b'#missing'),valid.replace(b'stroke:gray',b'filter:blur(5px)'),
                      valid.replace(b'stroke:gray',b'stroke:var(--theme)'),
                      valid.replace(b'url(#sky)',b'url(https://example.invalid/paint)')]:
            self.assertRaises(epub.EpubError,standard_epub.svg_asset,other)
            self.assertRaises(epub.EpubError,export,svg_book(other))
            changed=replace_images(compiled,lambda name,raw:(name,other if name.endswith('.svg') else raw))
            self.assertRaises(epub.EpubError,standard_epub.verify,changed,audit['source_documents'],audit['illustrations'])

    def test_legacy_export_checks_unlisted_svg(self):
        data=image_book(active=True)
        parsed=epub.parse(data,'source')
        self.assertRaises(epub.EpubError,epub.export,data,parsed['units'],{},parsed['opf'],draft=True)

    def test_zip_index_is_bounded_content_keyed_and_no_reinflation(self):
        epub._image_indexes.clear()
        data=fixture()
        opened=[]
        old=zipfile.ZipFile.open
        def instrument(self,*a,**k):
            stream=old(self,*a,**k)
            opened.append(stream.name)
            return stream
        with patch.object(zipfile.ZipFile,'open',instrument):
            reader.image_data(data,'art.png')
            self.assertGreater(len(opened),1)
            opened.clear()
            reader.image_data(bytes(bytearray(data)),'art.png')
            self.assertEqual(opened,['art.png'])
            self.assertRaises(ValueError,reader.image_data,data,'../art.png')
            self.assertRaises(ValueError,reader.image_data,data,'missing.png')
        for i in range(6):
            self.assertIn('data_url',reader.image_data(fixture({'note':str(i)}),'art.png'))
        self.assertLessEqual(len(epub._image_indexes),4)
        for bad in ('../outside','META-INF/encryption.xml'):
            self.assertRaises(epub.EpubError,reader.image_data,fixture({bad:b''}),'art.png')
