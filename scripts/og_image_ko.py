"""Renders site/og-ko.png, the Korean link preview for /ko/ pages, the way scripts/og-image.ko.html lays it out.

Pillow + fonttools + brotli, no browser:  python3 scripts/og_image_ko.py . site/og-ko.png
The words are the maintainer's own translations from i18n/ko.json (home page headline and subtitle)."""
import re, sys, io
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from fontTools.ttLib import TTFont
R = Path(sys.argv[1]); SITE = R / "site"; W, H = 1200, 630
def ttf(path, size):
    f = TTFont(str(path)); f.flavor = None; b = io.BytesIO(); f.save(b); b.seek(0)
    return ImageFont.truetype(b, size)
css = (SITE / "fonts/ko/fonts.css").read_text()
faces = []
for blk in re.findall(r"@font-face\s*{(.*?)}", css, re.S):
    fam = re.search(r"font-family: '([^']+)'", blk).group(1); wt = int(re.search(r"font-weight: (\d+)", blk).group(1))
    src = re.search(r"url\(\./files/([^)]+)\)", blk).group(1)
    ranges = []
    for r in re.search(r"unicode-range: ([^;]+);", blk).group(1).split(","):
        r = r.strip()[2:]
        a, _, b = r.partition("-"); ranges.append((int(a, 16), int(b or a, 16)))
    faces.append((fam, wt, src, ranges))
cache = {}
def font_for(fam, wt, ch, size):
    cp = ord(ch)
    for f, w, src, ranges in faces:
        if f == fam and w == wt and any(a <= cp <= b for a, b in ranges):
            k = (src, size)
            if k not in cache: cache[k] = ttf(SITE / "fonts/ko/files" / src, size)
            return cache[k]
    raise SystemExit(f"no {fam} {wt} for {ch!r}")
def runs(text, fam, wt, size):
    out = []
    for ch in text:
        f = font_for(fam, wt, ch, size)
        if out and out[-1][1] is f: out[-1][0] += ch
        else: out.append([ch, f])
    return out
def width(rs, ls=0):
    return sum(f.getlength(t) for t, f in rs) + ls * sum(len(t) for t, _ in rs)
def draw_line(d, x, y, rs, fill, ls=0):
    for t, f in rs:
        for ch in t:
            d.text((x, y), ch, font=f, fill=fill); x += f.getlength(ch) + ls

# photo: object-fit cover, position 50% 100%
bg = Image.new("RGBA", (W, H), (12, 12, 15, 255))
for n in ("hero-desk", "hero-stroke", "hero-pen"):
    im = Image.open(SITE / f"img/{n}.webp").convert("RGBA")
    s = max(W / im.width, H / im.height); im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    bg.alpha_composite(im, (-(im.width - W) // 2, -(im.height - H)))
# shade: radial ellipse 70% 55% at 50% 42%, rgba(12,12,15,.7) -> 0 at 75%; bottom 16% gradient
sh = Image.new("RGBA", (W, H)); px = sh.load()
cx, cy, rx, ry = W * .5, H * .42, W * .7, H * .55
for y in range(H):
    for x in range(W):
        d = (((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2) ** .5 / .75
        a = .7 * max(0, 1 - d)
        t = (H - y) / (H * .16); b = max(0, 1 - t)
        a = a + b - a * b
        px[x, y] = (12, 12, 15, round(255 * a))
bg.alpha_composite(sh)
# brand mark + name: same as the English image, copied from site/og.png (no Korean in it)
og = Image.open(SITE / "og.png").convert("RGBA")
bg.alpha_composite(og.crop((50, 36, 260, 92)), (50, 36))
d = ImageDraw.Draw(bg)
# tag, right-aligned at top 52 right 56
tag = "오픈 소스 · AGPL-3.0"
mono = ttf(SITE / "fonts/ibm-plex-mono-latin-400-normal.woff2", 19)
def tag_runs(text):
    rs = []
    for ch in text:
        f = mono if ord(ch) < 0x3000 else font_for("IBM Plex Sans KR", 400, ch, 19)
        if rs and rs[-1][1] is f: rs[-1][0] += ch
        else: rs.append([ch, f])
    return rs
tr = tag_runs(tag); ls = 19 * .04
draw_line(d, W - 56 - width(tr, ls), 52 - 3, tr, (0xbd, 0xbd, 0xc6), ls)
# headline + subtitle, centered, block centered with 40px bottom padding
h1 = ["모든 고객 인터뷰를", "우리 팀이 관리하는 한곳에"]; p = ["오픈 소스 인터뷰 저장소를 자체 서버에 무료로 설치하고,", "쓰고 있는 AI 키를 연결하세요."]
H1, LH1, P, LHP, GAP = 76, 76 * 1.2, 26, 26 * 1.5, 30
total = LH1 * 2 + GAP + LHP * 2
top = (H - 40 - total) / 2
shadow = Image.new("RGBA", (W, H)); sd = ImageDraw.Draw(shadow)
lines = []
for i, t in enumerate(h1):
    rs = runs(t, "Hahmlet", 600, H1); ls = -.02 * H1
    lines.append((rs, ls, top + i * LH1 + (LH1 - H1) / 2 - H1 * .08, (255, 255, 255)))
for i, t in enumerate(p):
    rs = runs(t, "IBM Plex Sans KR", 400, P)
    lines.append((rs, 0, top + 2 * LH1 + GAP + i * LHP + (LHP - P) / 2 - P * .1, (0xd6, 0xd6, 0xdc)))
for rs, ls, y, c in lines[:2]:
    draw_line(sd, (W - width(rs, ls)) / 2, y + 2, rs, (0, 0, 0, 128), ls)
bg.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(20)))
for rs, ls, y, c in lines:
    draw_line(d, (W - width(rs, ls)) / 2, y, rs, c, ls)
bg.convert("RGB").save(sys.argv[2], optimize=True)
