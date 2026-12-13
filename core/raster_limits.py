"""Bound image geometry before an embedded raster reaches a decoder.

Walk container and frame headers only. No pixel decompression or native codec.
"""
from struct import unpack_from
import epub

MAX_EDGE = 8192
MAX_PIXELS = 32 * 1024 * 1024
MAX_FRAMES = 120
MAX_FRAME_PIXELS = 64 * 1024 * 1024
MAX_CHUNKS = 65536
DISPLAY_BYTES = 8 * 1024 * 1024


def _require(ok):
    if not ok:
        raise epub.EpubError('圖片標頭、尺寸或影格結構不完整，請更換圖片或隱藏該圖')


def _size(width, height, frames=1):
    if not (0 < width <= MAX_EDGE and 0 < height <= MAX_EDGE and width*height <= MAX_PIXELS):
        raise epub.EpubError('圖片尺寸超限，每邊最多 8,192 像素，總計最多 3,355 萬像素')
    if not 1 <= frames <= MAX_FRAMES or frames*width*height > MAX_FRAME_PIXELS:
        raise epub.EpubError('動畫影格或累計像素超限，請改用靜態圖片')
    return width,height


def _frame(canvas, x, y, width, height):
    _size(width,height)
    _require(x+width <= canvas[0] and y+height <= canvas[1])


def _png(data):
    _require(len(data)>=33 and data[8:16]==b'\0\0\0\rIHDR')
    canvas=_size(*unpack_from('>II',data,16))
    pos=33
    count=0
    declared=None
    pixels=False
    for _ in range(MAX_CHUNKS):
        _require(pos+12<=len(data))
        length,tag=unpack_from('>I4s',data,pos)
        start=pos+8
        pos=start+length+4
        _require(pos<=len(data) and tag!=b'IHDR')
        if tag==b'acTL':
            _require(length==8 and declared is None and not pixels)
            declared=unpack_from('>I',data,start)[0]
            _size(*canvas,declared)
        elif tag==b'fcTL':
            _require(length==26 and declared is not None)
            w,h,x,y=unpack_from('>IIII',data,start+4)
            _frame(canvas,x,y,w,h)
            count+=1
            _require(count<=declared)
        elif tag==b'IDAT':
            pixels=True
        elif tag==b'fdAT':
            _require(count and length>=4)
        elif tag==b'IEND':
            _require(not length and pixels and count==(declared or 0))
            return canvas
    raise epub.EpubError('PNG 資料區塊過多')


def _jpeg(data):
    pos=2
    for _ in range(MAX_CHUNKS):
        _require(pos+4<=len(data) and data[pos]==255)
        pos+=1
        if data[pos]==255:
            continue
        tag=data[pos]
        pos+=1
        if tag==1 or 0xd0<=tag<=0xd7:
            continue
        _require(tag not in (0,0xd8,0xd9,0xda))
        length=unpack_from('>H',data,pos)[0]
        _require(length>=2 and pos+length<=len(data))
        if 0xc0<=tag<=0xcf and tag not in (0xc4,0xc8,0xcc):
            _require(length>=8)
            height,width=unpack_from('>HH',data,pos+3)
            return _size(width,height)
        pos+=length
    raise epub.EpubError('JPEG 標頭區塊過多')


def _gif(data):
    _require(len(data)>=13)
    canvas=_size(*unpack_from('<HH',data,6))
    def table(flags):
        return (6 << (flags&7)) if flags&128 else 0
    pos=13+table(data[10])
    frames=chunks=0
    while pos<len(data):
        kind=data[pos]
        pos+=1
        if kind==0x3b:
            _require(frames)
            return canvas
        if kind==0x2c:
            _require(pos+9<=len(data))
            _frame(canvas,*unpack_from('<HHHH',data,pos))
            frames+=1
            _size(*canvas,frames)
            pos+=9+table(data[pos+8])+1  # descriptor, palette and LZW size
        elif kind==0x21:
            pos+=1  # extension label
        else:
            raise epub.EpubError('GIF 影格結構不符')
        while True:
            chunks+=1
            _require(pos<len(data) and chunks<=MAX_CHUNKS)
            size=data[pos]
            pos+=size+1
            if size==0:
                break
    raise epub.EpubError('GIF 缺少結尾')


def _webp(data):
    _require(len(data)>=20 and unpack_from('<I',data,4)[0]+8==len(data))
    def uint24(i):
        return int.from_bytes(data[i:i+3],'little')
    def chunks(start,end):
        while start<end:
            _require(start+8<=end)
            tag,n=unpack_from('<4sI',data,start)
            start+=8
            _require(start+n+(n&1)<=end)
            yield tag,start,n
            start+=n+(n&1)
    def frame_size(tag,i,n):
        if tag==b'VP8L':
            _require(n>=5 and data[i]==47)
            bits=unpack_from('<I',data,i+1)[0]
            return _size(1+(bits&16383),1+((bits>>14)&16383))
        _require(n>=10 and data[i+3:i+6]==b'\x9d\x01\x2a')
        w,h=unpack_from('<HH',data,i+6)
        return _size(w&16383,h&16383)
    canvas=None
    frames=0
    animated=False
    for num,(tag,pos,n) in enumerate(chunks(12,len(data))):
        _require(num<MAX_CHUNKS)
        if tag==b'VP8X':
            _require(num==0 and n==10)
            canvas=_size(1+uint24(pos+4),1+uint24(pos+7))
            animated=bool(data[pos]&2)
        elif tag==b'ANMF':
            _require(animated and n>=16)
            frames+=1
            _size(*canvas,frames)
            w,h=1+uint24(pos+6),1+uint24(pos+9)
            _frame(canvas,2*uint24(pos),2*uint24(pos+3),w,h)
            found=False
            for j,(codec,i,length) in enumerate(chunks(pos+16,pos+n)):
                _require(j<MAX_CHUNKS)
                if codec in (b'VP8 ',b'VP8L'):
                    _require(not found and frame_size(codec,i,length)==(w,h))
                    found=True
            _require(found)
        elif tag in (b'VP8 ',b'VP8L'):
            _require(not animated and not frames)
            size=frame_size(tag,pos,n)
            _require(canvas is None or canvas==size)
            canvas=size
            frames=1
    _require(canvas and frames)
    return canvas


def mime(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data[:6] in (b'GIF87a',b'GIF89a'):
        return 'image/gif'
    if data[:4]==b'RIFF' and data[8:12]==b'WEBP':
        return 'image/webp'
    return None


def inspect(data,*,display=False):
    kind=mime(data)
    if not kind:
        return None,None
    if display and len(data)>DISPLAY_BYTES:
        raise epub.EpubError('圖片超過 8 MiB 閱讀上限')
    read={'image/png':_png,'image/jpeg':_jpeg,'image/gif':_gif,'image/webp':_webp}
    return kind,list(read[kind](data))
