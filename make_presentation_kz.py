# -*- coding: utf-8 -*-
"""Generate the Kazakh-language presentation about DocumentManager (22 slides, 16:9)."""

import os
import tempfile

from lxml import etree
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE, MSO_CONNECTOR
from pptx.enum.dml import MSO_LINE
from pptx.oxml.ns import qn

BASE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(BASE, "presentation_screenshots", "current", "clean")
OUT = os.path.join(BASE, "DocumentManager_Presentation_KZ.pptx")
PREP = os.path.join(tempfile.gettempdir(), "dm_presentation_kz_assets")
os.makedirs(PREP, exist_ok=True)

FONT = "Segoe UI"

# Palette: graphite / navy / white / light gray with blue-cyan accent.
NAVY = RGBColor(0x0A, 0x13, 0x24)
NAVY_2 = RGBColor(0x11, 0x1F, 0x38)
NAVY_3 = RGBColor(0x1B, 0x2E, 0x50)
BG = RGBColor(0xF4, 0xF7, 0xFB)
CARD = RGBColor(0xFF, 0xFF, 0xFF)
INK = RGBColor(0x11, 0x1C, 0x2E)
MUTED = RGBColor(0x5E, 0x6E, 0x85)
LINE = RGBColor(0xDA, 0xE3, 0xEF)
SOFT = RGBColor(0xEE, 0xF3, 0xFA)
BLUE = RGBColor(0x25, 0x63, 0xEB)
BLUE_DARK = RGBColor(0x1D, 0x4E, 0xD8)
BLUE_SOFT = RGBColor(0xE8, 0xF0, 0xFF)
CYAN = RGBColor(0x08, 0x91, 0xB2)
CYAN_SOFT = RGBColor(0xE2, 0xF5, 0xFA)
GREEN = RGBColor(0x0E, 0x9F, 0x6E)
GREEN_SOFT = RGBColor(0xE6, 0xF7, 0xF0)
AMBER = RGBColor(0xB4, 0x6A, 0x06)
AMBER_SOFT = RGBColor(0xFE, 0xF3, 0xE2)
RED = RGBColor(0xC2, 0x41, 0x3A)
RED_SOFT = RGBColor(0xFD, 0xEC, 0xEA)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
PALE = RGBColor(0xC7, 0xD3, 0xE6)
SLATE = RGBColor(0x33, 0x41, 0x55)

prs = Presentation()
prs.slide_width = Inches(13.333)
prs.slide_height = Inches(7.5)
BLANK = prs.slide_layouts[6]

SHAPES = {
    "rect": MSO_SHAPE.RECTANGLE,
    "round": MSO_SHAPE.ROUNDED_RECTANGLE,
    "oval": MSO_SHAPE.OVAL,
    "diamond": MSO_SHAPE.DIAMOND,
    "chevron": MSO_SHAPE.CHEVRON,
}


def soft_shadow(shape, blur=14, dist=5, alpha=13000):
    spPr = shape._element.spPr
    for old in spPr.findall(qn("a:effectLst")):
        spPr.remove(old)
    effect = etree.SubElement(spPr, qn("a:effectLst"))
    shdw = etree.SubElement(effect, qn("a:outerShdw"))
    shdw.set("blurRad", str(int(blur * 12700)))
    shdw.set("dist", str(int(dist * 12700)))
    shdw.set("dir", "5400000")
    shdw.set("algn", "ctr")
    shdw.set("rotWithShape", "0")
    clr = etree.SubElement(shdw, qn("a:srgbClr"))
    clr.set("val", "0A1324")
    a = etree.SubElement(clr, qn("a:alpha"))
    a.set("val", str(alpha))


def box(slide, x, y, w, h, fill=None, line=None, lw=0.9, kind="round",
        radius=0.09, shadow=False, dash=None):
    shp = slide.shapes.add_shape(SHAPES[kind], Inches(x), Inches(y), Inches(w), Inches(h))
    if fill is None:
        shp.fill.background()
    else:
        shp.fill.solid()
        shp.fill.fore_color.rgb = fill
    if line is None:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = line
        shp.line.width = Pt(lw)
        if dash is not None:
            shp.line.dash_style = dash
    if kind == "round" and radius is not None:
        try:
            shp.adjustments[0] = radius
        except Exception:
            pass
    shp.shadow.inherit = False
    if shadow:
        soft_shadow(shp)
    shp.text_frame.word_wrap = True
    return shp


def txt(slide, x, y, w, h, s, size=13, bold=False, color=INK,
        align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, font=FONT,
        spacing=1.06, space_after=0, italic=False):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = 0
    tf.margin_right = 0
    tf.margin_top = 0
    tf.margin_bottom = 0
    tf.vertical_anchor = anchor
    lines = str(s).split("\n")
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = spacing
        if space_after:
            p.space_after = Pt(space_after)
        r = p.add_run()
        r.text = line
        r.font.size = Pt(size)
        r.font.bold = bold
        r.font.italic = italic
        r.font.color.rgb = color
        r.font.name = font
    return tb


def card(slide, x, y, w, h, fill=CARD, border=LINE, radius=0.08,
         shadow=True, accent=None, accent_w=0.07):
    shp = box(slide, x, y, w, h, fill=fill, line=border, lw=0.8, radius=radius, shadow=shadow)
    if accent is not None:
        box(slide, x, y + 0.16, accent_w, h - 0.32, fill=accent, kind="round", radius=0.5)
    return shp


def chip(slide, x, y, w, h, label, fill=BLUE_SOFT, color=BLUE_DARK,
         size=10, bold=True, border=None):
    box(slide, x, y, w, h, fill=fill, line=border, radius=0.5)
    txt(slide, x, y, w, h, label, size=size, bold=bold, color=color,
        align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)


def badge(slide, x, y, size, label, fill=BLUE_SOFT, color=BLUE_DARK, fsize=12):
    box(slide, x, y, size, size, fill=fill, radius=0.22)
    txt(slide, x, y, size, size, label, size=fsize, bold=True, color=color,
        align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)


def line(slide, x1, y1, x2, y2, color=BLUE, lw=1.8, arrow=True, dash=None):
    conn = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    conn.line.color.rgb = color
    conn.line.width = Pt(lw)
    if dash is not None:
        conn.line.dash_style = dash
    if arrow:
        ln = conn.line._get_or_add_ln()
        tail = etree.SubElement(ln, qn("a:tailEnd"))
        tail.set("type", "triangle")
        tail.set("w", "med")
        tail.set("len", "med")
    return conn


def rounded_png(name, radius=20):
    src = os.path.join(ASSETS, name)
    dst = os.path.join(PREP, f"r{radius}_{name}")
    if os.path.exists(dst):
        return dst
    im = Image.open(src).convert("RGBA")
    w, h = im.size
    scale = 3
    mask = Image.new("L", (w * scale, h * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, w * scale - 1, h * scale - 1], radius=radius * scale, fill=255
    )
    mask = mask.resize((w, h), Image.LANCZOS)
    im.putalpha(mask)
    im.save(dst)
    return dst


def pic(slide, name, x, y, w, h=None, radius=16, shadow=True):
    path = rounded_png(name, radius)
    if h is None:
        iw, ih = Image.open(path).size
        h = w * ih / iw
    p = slide.shapes.add_picture(path, Inches(x), Inches(y), Inches(w), Inches(h))
    if shadow:
        soft_shadow(p, blur=20, dist=7, alpha=17000)
    return p


def wnums(slide, x, y, w, h, items, fill=CARD, border=LINE, num_color=BLUE,
          gap=12, title_size=14, body_size=10.5, accent=BLUE):
    """Vertical numbered list inside one panel."""
    card(slide, x, y, w, h, fill=fill, border=border)
    row_h = (h - 0.36) / len(items)
    for i, (t, b) in enumerate(items):
        cy = y + 0.18 + i * row_h
        badge(slide, x + 0.22, cy + (row_h - 0.38) / 2 - 0.05, 0.38, f"{i + 1}", fill=BLUE_SOFT, color=num_color, fsize=11)
        txt(slide, x + 0.75, cy, w - 0.95, 0.3, t, size=title_size, bold=True, color=INK)
        if b:
            txt(slide, x + 0.75, cy + 0.31, w - 0.95, row_h - 0.34, b, size=body_size, color=MUTED, spacing=1.0)


def bullets(slide, x, y, w, h, items, size=12.5, color=INK, dot=BLUE, gap=8, lead_bold=True):
    for i, item in enumerate(items):
        lead, rest = item if isinstance(item, tuple) else ("", item)
        cy = y + i * gap * 1.9 if False else None
    # dynamic layout: each item gets its own textbox
    cy = y
    for item in items:
        lead, rest = item if isinstance(item, tuple) else ("", item)
        box(slide, x, cy + 0.075, 0.09, 0.09, fill=dot, kind="oval")
        tb = slide.shapes.add_textbox(Inches(x + 0.22), Inches(cy - 0.03), Inches(w - 0.22), Inches(0.5))
        tf = tb.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        p = tf.paragraphs[0]
        p.line_spacing = 1.04
        r0 = p.add_run(); r0.text = lead; r0.font.size = Pt(size); r0.font.bold = lead_bold; r0.font.color.rgb = color; r0.font.name = FONT
        r1 = p.add_run(); r1.text = rest; r1.font.size = Pt(size); r1.font.color.rgb = MUTED; r1.font.name = FONT
        lines = max(1, int((len(lead) + len(rest)) / max(30, int((w - 0.22) * 11.5))) + 1)
        cy += 0.28 * lines + 0.27
    return cy


def base(eyebrow, title, page, title_size=27):
    s = prs.slides.add_slide(BLANK)
    s.background.fill.solid()
    s.background.fill.fore_color.rgb = BG
    # subtle corner decoration
    box(s, 11.35, -0.85, 2.6, 2.6, fill=SOFT, kind="oval")
    box(s, 12.25, 0.22, 0.55, 0.55, fill=BLUE_SOFT, kind="oval")
    box(s, 0.66, 0.5, 0.09, 0.3, fill=BLUE, radius=0.5)
    txt(s, 0.87, 0.48, 11.6, 0.25, eyebrow.upper(), size=10, bold=True, color=BLUE)
    txt(s, 0.66, 0.84, 11.9, 0.62, title, size=title_size, bold=True, color=INK)
    txt(s, 0.66, 7.15, 7.0, 0.22, "DocumentManager  ·  Корпоративтік электрондық құжат айналымы", size=8.5, color=MUTED)
    txt(s, 11.85, 7.15, 0.82, 0.22, f"{page:02d} / 22", size=8.5, color=MUTED, align=PP_ALIGN.RIGHT)
    return s


def notes(slide, text):
    slide.notes_slide.notes_text_frame.text = text


# ===========================================================================
# 1. Title
# ===========================================================================
s = prs.slides.add_slide(BLANK)
s.background.fill.solid()
s.background.fill.fore_color.rgb = NAVY
box(s, 8.6, -2.1, 6.2, 6.2, fill=NAVY_2, kind="oval")
box(s, 10.5, 4.9, 4.1, 4.1, fill=NAVY_3, kind="oval")
box(s, 7.2, 0.5, 0.55, 0.55, fill=BLUE, kind="oval")
box(s, 12.2, 5.9, 0.3, 0.3, fill=RGBColor(0x38, 0xBD, 0xF8), kind="oval")
# thin grid accents
for i in range(5):
    box(s, 7.0 + i * 0.32, 6.4, 0.05, 0.05, fill=RGBColor(0x33, 0x4C, 0x77), kind="oval")

b = box(s, 0.78, 0.88, 2.75, 0.38, fill=NAVY_3, line=RGBColor(0x2A, 0x40, 0x68), radius=0.5)
txt(s, 0.78, 0.88, 2.75, 0.38, "EDMS  ·  /api/v1", size=10, bold=True, color=RGBColor(0x93, 0xC5, 0xFD),
    align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)

txt(s, 0.74, 1.55, 7.4, 1.0, "DocumentManager", size=50, bold=True, color=WHITE)
txt(s, 0.78, 2.6, 7.2, 0.7, "Корпоративтік электрондық\nқұжат айналымы жүйесі", size=23, bold=True,
    color=RGBColor(0xDC, 0xE7, 0xFA), spacing=1.05)
txt(s, 0.78, 3.72, 6.8, 0.4, "«Құжаттарды басқарудың жаңа тәсілі»", size=15, color=RGBColor(0x93, 0xC5, 0xFD), italic=True)
box(s, 0.78, 4.32, 2.1, 0.05, fill=BLUE, kind="rect")
txt(s, 0.78, 4.58, 7.1, 0.35, "Құжаттар  ·  Хат-хабар  ·  Келісімшарттар  ·  Келісу  ·  Аналитика",
    size=12, color=PALE)
# author block
box(s, 0.78, 5.55, 3.9, 0.92, fill=NAVY_2, line=RGBColor(0x27, 0x3C, 0x62), radius=0.14)
txt(s, 1.02, 5.7, 3.4, 0.2, "АВТОРЫ", size=8.5, bold=True, color=RGBColor(0x7F, 0xA8, 0xE8))
txt(s, 1.02, 5.95, 3.4, 0.35, "Жеңіс Алдияр", size=16, bold=True, color=WHITE)
# tech chips
tech = ["Python", "FastAPI", "SQLite", "Web + Desktop"]
tx = 0.78
for label in tech:
    w = 0.42 + len(label) * 0.085
    chip(s, tx, 6.68, w, 0.3, label, fill=NAVY_3, color=PALE, size=9, border=RGBColor(0x2A, 0x40, 0x68))
    tx += w + 0.1

# dashboard mockup
pic(s, "dark_kz.png", 7.62, 1.34, 5.05, radius=18, shadow=True)
box(s, 7.62, 1.34, 5.05, 0.34, fill=NAVY_2, radius=0.5)
txt(s, 7.86, 1.38, 4.6, 0.24, "●  DocumentManager · Web · Қазақ тілі · Қараңғы тақырып", size=7.5, color=PALE)
card(s, 8.12, 4.78, 4.25, 0.64, fill=NAVY_2, border=RGBColor(0x2A, 0x40, 0x68), shadow=True)
txt(s, 8.34, 4.9, 3.9, 0.4, "Нақты интерфейс: басқару панелі\n3 тіл  ·  ашық / қараңғы тақырып", size=8.5, color=PALE, spacing=1.0)
notes(s, "Кіріспе: DocumentManager — корпоративтік электрондық құжат айналымы жүйесі. Авторы — Жеңіс Алдияр. Жүйе құжаттарды, хат-хабарды, келісімшарттарды, келісуді және аналитиканы бір ортада біріктіреді.")

# ===========================================================================
# 2. Problem
# ===========================================================================
s = base("МӘСЕЛЕ", "Құжат айналымындағы қиындықтар", 2)
card(s, 0.66, 1.58, 5.55, 4.62, fill=CARD)
chip(s, 0.94, 1.82, 1.6, 0.32, "БҰРЫНҒЫ ТӘСІЛ", fill=RED_SOFT, color=RED, size=9)
problems = [
    ("Бөлшектенген сақтау", "құжаттар поштада, қалталарда және қағаз түрінде"),
    ("Іздеуге көп уақыт", "қажетті ақпаратты табу ұзаққа созылады"),
    ("Келісуді бақылау қиын", "кім, қашан және қандай шешім қабылдағаны белгісіз"),
    ("Мерзімдер жоғалады", "келісімшарт пен хат мерзімін қадағалау қиын"),
    ("Бөлімдер арасында алшақтық", "филиалдар арасында ақпарат алмасу тиімсіз"),
]
for i, (t, b) in enumerate(problems):
    cy = 2.36 + i * 0.72
    box(s, 0.98, cy + 0.05, 0.3, 0.3, fill=RED_SOFT, kind="oval")
    txt(s, 0.98, cy + 0.05, 0.3, 0.3, "×", size=11, bold=True, color=RED, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    txt(s, 1.46, cy - 0.02, 4.5, 0.26, t, size=12.5, bold=True, color=INK)
    txt(s, 1.46, cy + 0.24, 4.45, 0.24, b, size=9.5, color=MUTED)

card(s, 7.12, 1.58, 5.55, 4.62, fill=CARD, border=RGBColor(0xBF, 0xD5, 0xFF))
chip(s, 7.4, 1.82, 1.85, 0.32, "ЖҮЙЕЛЕНГЕН ТӘСІЛ", fill=BLUE_SOFT, color=BLUE_DARK, size=9)
solved = [
    ("Бірыңғай құжат қоры", "барлық құжат бір орталықтандырылған жерде"),
    ("Жылдам іздеу және сүзу", "мәтін, санат, мәртебе, күн және филиал бойынша"),
    ("Ашық келісу маршруты", "кезекті немесе параллель келісу, толық тарих"),
    ("Мерзім ескертулері", "хат пен келісімшарттың мерзімі алдын ала ескеріледі"),
    ("Рөлдік қолжетімділік", "әр филиал өз құжаттарын ғана көреді"),
]
for i, (t, b) in enumerate(solved):
    cy = 2.36 + i * 0.72
    box(s, 7.44, cy + 0.05, 0.3, 0.3, fill=GREEN_SOFT, kind="oval")
    txt(s, 7.44, cy + 0.05, 0.3, 0.3, "✓", size=10, bold=True, color=GREEN, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    txt(s, 7.92, cy - 0.02, 4.5, 0.26, t, size=12.5, bold=True, color=INK)
    txt(s, 7.92, cy + 0.24, 4.45, 0.24, b, size=9.5, color=MUTED)

# center arrow
box(s, 6.27, 3.45, 0.78, 0.78, fill=BLUE, kind="oval", shadow=True)
txt(s, 6.27, 3.45, 0.78, 0.78, "→", size=24, bold=True, color=WHITE, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)

box(s, 0.66, 6.34, 12.0, 0.46, fill=NAVY, radius=0.14)
txt(s, 0.92, 6.34, 11.55, 0.46, "НӘТИЖЕ:  ақпарат бір жерде  ·  процестер бақыланады  ·  шешім тезірек қабылданады", size=10.5,
    bold=True, color=WHITE, anchor=MSO_ANCHOR.MIDDLE)
notes(s, "Мәселе: құжаттар әр жерде сақталады, іздеу мен келісуді бақылау қиын, мерзімдер жоғалады. Жүйе бұл мәселелерді бір цифрлық ортада шешеді.")

# ===========================================================================
# 3. Goal and tasks
# ===========================================================================
s = base("МАҚСАТ ЖӘНЕ МІНДЕТТЕР", "Мақсат: бірыңғай цифрлық орта", 3)
box(s, 0.66, 1.58, 4.55, 4.72, fill=NAVY, radius=0.1)
# target rings
for i, d in enumerate([1.55, 1.1, 0.65]):
    box(s, 1.05 + (1.55 - d) / 2, 1.95 + (1.55 - d) / 2, d, d,
        fill=None, line=RGBColor(0x2F, 0x4A, 0x7A), lw=1.4, kind="oval")
box(s, 1.66, 2.56, 0.33, 0.33, fill=BLUE, kind="oval")
txt(s, 2.9, 2.12, 2.0, 0.5, "МАҚСАТ", size=10.5, bold=True, color=RGBColor(0x93, 0xC5, 0xFD))
txt(s, 1.0, 3.75, 3.85, 1.65,
    "Құжаттар мен ұйымдық процестерді бірыңғай цифрлық ортада басқаруға мүмкіндік беретін жүйе құру.",
    size=17.5, bold=True, color=WHITE, spacing=1.12)
txt(s, 1.0, 5.55, 3.85, 0.45, "Бір API  ·  бір деректер қоры  ·  үш клиент", size=10.5, color=PALE)

tasks = [
    ("Құжаттарды орталықтандырып сақтау", "барлық құжат бір қорда, іздеуге дайын"),
    ("Іздеу мен сүзуді жеңілдету", "мәтін, санат, мәртебе, автор, күн, филиал бойынша"),
    ("Келісу процестерін автоматтандыру", "кезекті және параллель маршруттар, шешімдер тарихы"),
    ("Қолжетімділікті рөлдер бойынша бөлу", "admin, editor, viewer және филиал/бөлім аймағы"),
    ("Есептер мен аналитика қалыптастыру", "дашборд, графиктер, Excel және PDF экспорты"),
]
for i, (t, b) in enumerate(tasks):
    cy = 1.6 + i * 0.96
    card(s, 5.55, cy, 7.1, 0.82, fill=CARD, shadow=False)
    badge(s, 5.78, cy + 0.17, 0.48, f"0{i + 1}", fill=BLUE_SOFT, color=BLUE_DARK, fsize=11)
    txt(s, 6.45, cy + 0.13, 5.95, 0.28, t, size=13, bold=True, color=INK)
    txt(s, 6.45, cy + 0.43, 5.95, 0.26, b, size=9.8, color=MUTED)
notes(s, "Мақсат — бірыңғай цифрлық орта құру. Бес негізгі міндет: орталықтандыру, іздеу, келісуді автоматтандыру, рөлдік қолжетімділік және есептілік.")

# ===========================================================================
# 4. What is DocumentManager (hub and modules)
# ===========================================================================
s = base("ЖҮЙЕ ТУРАЛЫ", "DocumentManager дегеніміз не?", 4)
txt(s, 0.66, 1.48, 12.0, 0.32,
    "Ұйымның құжаттары, хат-хабары, келісімшарттары және келісуі — бір байланысқан ортада.",
    size=12, color=MUTED)

hub_x, hub_y, hub_w, hub_h = 4.78, 2.78, 3.78, 1.72
box(s, hub_x, hub_y, hub_w, hub_h, fill=NAVY, radius=0.16, shadow=True)
txt(s, hub_x, hub_y + 0.26, hub_w, 0.45, "DocumentManager", size=21, bold=True, color=WHITE, align=PP_ALIGN.CENTER)
txt(s, hub_x, hub_y + 0.82, hub_w, 0.4, "REST API /api/v1  ·  SQLite", size=10, color=RGBColor(0x93, 0xC5, 0xFD), align=PP_ALIGN.CENTER)
txt(s, hub_x, hub_y + 1.13, hub_w, 0.3, "16 кесте  ·  файлдар storage/ ішінде", size=9, color=PALE, align=PP_ALIGN.CENTER)

left_mods = [
    ("Құжаттар", "құру, өңдеу, іздеу, мұрағат"),
    ("Хат-хабарлар", "кіріс / шығыс, автонөмір"),
    ("Келісімшарттар", "мерзім, контрагент, ескерту"),
]
right_mods = [
    ("Келісу", "кезекті және параллель маршрут"),
    ("Филиалдар мен бөлімдер", "ұйымдық құрылым және аймақ"),
    ("Пайдаланушылар", "рөлдер, сессиялар, профиль"),
]
for i, (t, b) in enumerate(left_mods):
    cy = 1.98 + i * 1.03
    c = card(s, 0.68, cy, 3.1, 0.86, fill=CARD, shadow=False)
    txt(s, 0.94, cy + 0.14, 2.65, 0.28, t, size=13, bold=True, color=INK)
    txt(s, 0.94, cy + 0.44, 2.65, 0.25, b, size=9.4, color=MUTED)
    line(s, 3.78, cy + 0.43, hub_x - 0.03, 3.5 if i == 1 else (3.35 if i == 0 else 3.95), color=RGBColor(0x9D, 0xB9, 0xE8), lw=1.2, arrow=False)
for i, (t, b) in enumerate(right_mods):
    cy = 1.98 + i * 1.03
    card(s, 9.56, cy, 3.1, 0.86, fill=CARD, shadow=False)
    txt(s, 9.82, cy + 0.14, 2.65, 0.28, t, size=13, bold=True, color=INK)
    txt(s, 9.82, cy + 0.44, 2.65, 0.25, b, size=9.4, color=MUTED)
    line(s, hub_x + hub_w + 0.03, 3.5 if i == 1 else (3.35 if i == 0 else 3.95), 9.56, cy + 0.43, color=RGBColor(0x9D, 0xB9, 0xE8), lw=1.2, arrow=False)

# bottom module
card(s, 4.78, 5.28, 3.78, 0.82, fill=CARD, shadow=False)
txt(s, 5.04, 5.4, 3.3, 0.28, "Аналитика және есептілік", size=13, bold=True, color=INK)
txt(s, 5.04, 5.7, 3.3, 0.25, "дашборд, графиктер, Excel / PDF", size=9.4, color=MUTED)
line(s, hub_x + hub_w / 2, hub_y + hub_h + 0.03, hub_x + hub_w / 2, 5.25, color=RGBColor(0x9D, 0xB9, 0xE8), lw=1.2, arrow=False)

chip(s, 0.68, 6.32, 3.1, 0.34, "Бірыңғай деректер қоры", fill=SOFT, color=SLATE, size=9.5, border=LINE)
chip(s, 4.78, 6.32, 3.78, 0.34, "Серверде тексерілетін құқықтар", fill=BLUE_SOFT, color=BLUE_DARK, size=9.5)
chip(s, 9.56, 6.32, 3.1, 0.34, "3 тіл  ·  2 тақырып", fill=SOFT, color=SLATE, size=9.5, border=LINE)
notes(s, "DocumentManager — өзара байланысқан жеті модульден тұратын жүйе: құжаттар, хат-хабар, келісімшарттар, келісу, ұйымдық құрылым, пайдаланушылар және аналитика.")

# ===========================================================================
# 5. Architecture
# ===========================================================================
s = base("АРХИТЕКТУРА", "Гибридті архитектура: бір backend — екі клиент", 5)

# clients
card(s, 0.66, 1.6, 2.46, 1.32, fill=CARD)
txt(s, 0.86, 1.74, 2.05, 0.28, "Web-клиент", size=12.5, bold=True, color=INK)
txt(s, 0.86, 2.03, 2.05, 0.26, "HTML · CSS · JavaScript", size=9.2, color=MUTED)
txt(s, 0.86, 2.3, 2.05, 0.4, "Браузер\nHttpOnly cookie", size=8.6, color=BLUE_DARK)
card(s, 0.66, 3.2, 2.46, 1.32, fill=CARD)
txt(s, 0.86, 3.34, 2.05, 0.28, "Desktop-клиент", size=12.5, bold=True, color=INK)
txt(s, 0.86, 3.63, 2.05, 0.26, "Tkinter GUI · консоль", size=9.2, color=MUTED)
txt(s, 0.86, 3.9, 2.05, 0.4, "HTTPX\nBearer токені жадында", size=8.6, color=BLUE_DARK)
# local mode (dashed)
box(s, 0.66, 4.95, 2.46, 0.98, fill=SOFT, line=RGBColor(0x9F, 0xB3, 0xCF), lw=1.0, radius=0.1, dash=MSO_LINE.DASH)
txt(s, 0.86, 5.07, 2.05, 0.26, "--local режимі", size=11, bold=True, color=SLATE)
txt(s, 0.86, 5.35, 2.05, 0.42, "SQLite-пен тікелей жұмыс\n(үйлесімділік режимі)", size=8.4, color=MUTED)

# API panel
box(s, 4.0, 1.55, 4.62, 4.38, fill=NAVY, radius=0.12, shadow=True)
txt(s, 4.26, 1.76, 4.1, 0.3, "REST API  /api/v1", size=16, bold=True, color=WHITE)
txt(s, 4.26, 2.13, 4.1, 0.26, "FastAPI · Uvicorn · Pydantic v2", size=9.5, color=RGBColor(0x93, 0xC5, 0xFD))
box(s, 4.26, 2.48, 4.1, 0.02, fill=RGBColor(0x2A, 0x40, 0x68), kind="rect")
chips = ["Auth · Users", "Documents", "Organization", "Correspondence", "Contracts", "Approvals", "Notifications", "Analytics", "Attachments · OCR"]
for i, label in enumerate(chips):
    cx = 4.24 + (i % 3) * 1.4
    cy = 2.68 + (i // 3) * 0.46
    box(s, cx, cy, 1.3, 0.36, fill=NAVY_3, line=RGBColor(0x30, 0x49, 0x74), radius=0.35)
    txt(s, cx, cy, 1.3, 0.36, label, size=7.7, bold=True, color=PALE, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
txt(s, 4.26, 4.28, 4.1, 0.62, "OpenAPI /docs  ·  рөлдер мен көріну аймағы\nсерверде тексеріледі", size=8.7, color=PALE, spacing=1.12)
txt(s, 4.26, 5.12, 4.1, 0.62, "Бірдей ережелер:\nWeb пен Desktop бір API-ді пайдаланады", size=8.8, color=WHITE, spacing=1.12)

# data layer
card(s, 9.38, 1.6, 3.28, 1.78, fill=CARD)
txt(s, 9.62, 1.76, 2.85, 0.3, "SQLite · documents.db", size=13, bold=True, color=INK)
txt(s, 9.62, 2.12, 2.85, 0.9, "16 кесте: documents, users, sessions,\nbranches, departments, correspondence,\ncontracts, approvals, notifications...", size=8.8, color=MUTED, spacing=1.15)
card(s, 9.38, 3.6, 3.28, 1.32, fill=CARD)
txt(s, 9.62, 3.75, 2.85, 0.3, "storage/ қоймасы", size=13, bold=True, color=INK)
txt(s, 9.62, 4.1, 2.85, 0.62, "Тіркеме файлдары\nUUID атауы · SHA-256 тексеру", size=8.8, color=MUTED, spacing=1.15)

# arrows and labels
line(s, 3.14, 2.26, 3.96, 2.9, color=BLUE, lw=1.8)
line(s, 3.14, 3.86, 3.96, 3.55, color=BLUE, lw=1.8)
txt(s, 3.08, 2.42, 1.0, 0.22, "HTTP / JSON", size=7.8, color=MUTED)
line(s, 8.64, 2.9, 9.34, 2.5, color=BLUE, lw=1.8)
line(s, 8.64, 3.55, 9.34, 4.15, color=BLUE, lw=1.8)
txt(s, 8.62, 3.1, 0.7, 0.2, "SQL", size=7.8, color=MUTED)
txt(s, 8.5, 4.3, 0.85, 0.2, "файлдар", size=7.8, color=MUTED)
# dashed --local route around API to SQLite
line(s, 1.89, 5.94, 1.89, 6.34, color=RGBColor(0x8A, 0x9B, 0xB4), lw=1.2, arrow=False, dash=MSO_LINE.DASH)
line(s, 1.89, 6.34, 8.98, 6.34, color=RGBColor(0x8A, 0x9B, 0xB4), lw=1.2, arrow=False, dash=MSO_LINE.DASH)
line(s, 8.98, 6.34, 8.98, 3.34, color=RGBColor(0x8A, 0x9B, 0xB4), lw=1.2, arrow=False, dash=MSO_LINE.DASH)
line(s, 8.98, 3.34, 9.34, 3.34, color=RGBColor(0x8A, 0x9B, 0xB4), lw=1.2, arrow=True, dash=MSO_LINE.DASH)
txt(s, 4.6, 6.38, 4.2, 0.22, "--local: SQLite-ке тікелей сұраныс", size=8, color=MUTED)

box(s, 0.66, 6.62, 6.0, 0.34, fill=BLUE_SOFT, radius=0.3)
txt(s, 0.86, 6.62, 5.7, 0.34, "Бір деректер қоры · бір API · екі интерфейс", size=9.5, bold=True, color=BLUE_DARK, anchor=MSO_ANCHOR.MIDDLE)
notes(s, "Архитектура гибридті: Web пен Desktop бір FastAPI backend арқылы /api/v1 арқылы жұмыс істейді. Деректер SQLite-те (documents.db), тіркеме файлдары storage/ қалтасында сақталады. Desktop-та --local режимі бар.")

# ===========================================================================
# 6. Technologies
# ===========================================================================
s = base("ТЕХНОЛОГИЯЛАР", "Қолданылған технологиялар", 6)
tech = [
    ("Py", "Python", "негізгі бағдарламалау тілі", BLUE_SOFT, BLUE_DARK),
    ("FA", "FastAPI", "REST API сервері", BLUE_SOFT, BLUE_DARK),
    ("UV", "Uvicorn", "ASGI сервері", BLUE_SOFT, BLUE_DARK),
    ("Pd", "Pydantic v2", "деректерді тексеру", BLUE_SOFT, BLUE_DARK),
    ("DB", "SQLite", "жеңіл деректер қоры", CYAN_SOFT, CYAN),
    ("Tk", "Tkinter", "Desktop GUI интерфейсі", BLUE_SOFT, BLUE_DARK),
    ("JS", "HTML / CSS / JS", "Web-клиент", BLUE_SOFT, BLUE_DARK),
    ("HX", "HTTPX", "API сұраныстары", BLUE_SOFT, BLUE_DARK),
    ("OCR", "RapidOCR", "мәтінді тану · ONNX · PyMuPDF", CYAN_SOFT, CYAN),
    ("XL", "OpenPyXL", "Excel есептері", BLUE_SOFT, BLUE_DARK),
    ("PDF", "FPDF2", "PDF есептері", BLUE_SOFT, BLUE_DARK),
    ("PT", "Pytest", "автоматты тестілеу", BLUE_SOFT, BLUE_DARK),
]
for i, (mono, name, role, softc, strongc) in enumerate(tech):
    x = 0.66 + (i % 4) * 3.06
    y = 1.56 + (i // 4) * 1.6
    card(s, x, y, 2.87, 1.42, fill=CARD, shadow=False)
    badge(s, x + 0.2, y + 0.18, 0.46, mono, fill=softc, color=strongc, fsize=9.5)
    txt(s, x + 0.2, y + 0.74, 2.48, 0.3, name, size=13, bold=True, color=INK)
    txt(s, x + 0.2, y + 1.05, 2.48, 0.26, role, size=9.3, color=MUTED)
box(s, 0.66, 6.48, 12.0, 0.38, fill=SOFT, radius=0.14)
txt(s, 0.9, 6.48, 11.55, 0.38, "Деректер: documents.db  ·  файлдар: storage/  ·  API: /api/v1  ·  OCR моделі: PP-OCRv5 (кирилл)", size=9.5, color=SLATE, anchor=MSO_ANCHOR.MIDDLE)
notes(s, "Технологиялық негіз: Python, FastAPI, Uvicorn, Pydantic v2, SQLite, Tkinter, HTML/CSS/JavaScript, HTTPX, RapidOCR, OpenPyXL, FPDF2 және Pytest.")

# ===========================================================================
# 7. Dashboard
# ===========================================================================
s = base("ИНТЕРФЕЙС · ЖҰМЫС КЕҢІСТІГІ", "Басқару панелі: бір экранда негізгі көрініс", 7)
card(s, 0.66, 1.55, 3.58, 5.05, fill=CARD)
items7 = [
    ("Көрсеткіш карточкалары", "барлық, белсенді, келісуде және мұрағаттағы құжаттар"),
    ("14 күндік белсенділік графигі", "әрекеттер мен жаңа құжаттар динамикасы"),
    ("Жылдам әрекеттер", "кіріс / шығыс хат, келісімшарт, келісу, есеп"),
    ("Хабарландырулар мен соңғы әрекеттер", "мерзімдер, тағайындаулар және өзгерістер"),
]
for i, (t, b) in enumerate(items7):
    cy = 1.78 + i * 1.18
    badge(s, 0.9, cy + 0.04, 0.42, f"{i + 1}", fill=BLUE_SOFT, color=BLUE_DARK, fsize=11)
    txt(s, 1.45, cy - 0.02, 2.6, 0.54, t, size=11.8, bold=True, color=INK, spacing=1.02)
    txt(s, 1.45, cy + 0.52, 2.55, 0.5, b, size=9.2, color=MUTED, spacing=1.08)
    if i < 3:
        box(s, 0.9, cy + 1.02, 3.05, 0.012, fill=LINE, kind="rect")
pic(s, "dashboard.png", 4.5, 1.55, 8.18, radius=16)
txt(s, 4.5, 6.7, 8.1, 0.25, "Нақты интерфейс: «Рабочее пространство» бөлімі (демонстрациялық деректер)", size=8.5, color=MUTED)
notes(s, "Басқару панелінде негізгі көрсеткіштер, 14 күндік белсенділік графигі, жылдам әрекеттер, хабарландырулар және соңғы құжаттар көрсетіледі.")

# ===========================================================================
# 8. Document management
# ===========================================================================
s = base("ҚҰЖАТТАРДЫ БАСҚАРУ", "Құжаттар: толық өмірлік цикл", 8)
card(s, 0.66, 1.55, 3.42, 5.05, fill=CARD)
feat8 = [
    "Қосу және өңдеу",
    "Жою (растаумен)",
    "Іздеу: өрістер + OCR мәтіні",
    "Сүзу және сұрыптау",
    "Беттеу және бет өлшемі",
    "Мұрағаттау және қалпына келтіру",
    "Өзгерістер тарихы",
    "Файл тіркеу (10 МиБ дейін)",
]
for i, item in enumerate(feat8):
    cy = 1.82 + i * 0.58
    box(s, 0.92, cy + 0.02, 0.28, 0.28, fill=BLUE_SOFT, kind="oval")
    txt(s, 0.92, cy + 0.02, 0.28, 0.28, "✓", size=9, bold=True, color=BLUE_DARK, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    txt(s, 1.34, cy, 2.6, 0.34, item, size=10.6, bold=(i < 2), color=INK, anchor=MSO_ANCHOR.MIDDLE)
pic(s, "documents.png", 4.32, 1.55, 6.75, radius=14)
pic(s, "doc_card_only.png", 8.48, 2.48, 3.88, radius=14)
chip(s, 4.32, 6.78, 3.4, 0.26, "Кесте: сүзгілер, статустар, беттеу", fill=SOFT, color=SLATE, size=8.2, border=LINE)
chip(s, 8.48, 6.78, 3.88, 0.26, "Карточка: тіркемелер және тарих", fill=BLUE_SOFT, color=BLUE_DARK, size=8.2)
notes(s, "Құжаттармен толық цикл: қосу, өңдеу, жою, іздеу, сүзу, сұрыптау, беттеу, мұрағаттау, қалпына келтіру, тарих және файл тіркеу. Оң жақта нақты құжат карточкасы көрсетілген.")

# ===========================================================================
# 9. OCR and smart search
# ===========================================================================
s = base("ІЗДЕУ ЖӘНЕ OCR", "Ақылды іздеу: сканерленген құжат ішінен де табады", 9)
ocr = [
    ("1", "Кіріс файл", "PDF · PNG · JPG\nGIF · WebP\nСкан немесе фото", BLUE_SOFT, BLUE_DARK),
    ("2", "OCR қабаты", "RapidOCR · PP-OCRv5\nONNX Runtime · PyMuPDF\n200 DPI", CYAN_SOFT, CYAN),
    ("3", "Мәтін", "20 000 таңбаға дейін\nPDF: 10 бетке дейін\n≥40 таңба — мәтіндік қабат", BLUE_SOFT, BLUE_DARK),
    ("4", "Іздеу жүйесі", "Мәтін құжат іздеуіне қосылады:\nтақырып, сипаттама,\nбарлық өрістер және OCR", BLUE_SOFT, BLUE_DARK),
]
for i, (num, title, body, softc, strongc) in enumerate(ocr):
    x = 0.66 + i * 3.12
    card(s, x, 1.58, 2.58, 2.28, fill=CARD)
    badge(s, x + 0.2, 1.76, 0.4, num, fill=softc, color=strongc, fsize=11)
    txt(s, x + 0.72, 1.78, 1.75, 0.32, title, size=13.5, bold=True, color=INK, anchor=MSO_ANCHOR.MIDDLE)
    txt(s, x + 0.2, 2.42, 2.2, 1.2, body, size=10.2, color=MUTED, spacing=1.28)
    if i < 3:
        line(s, x + 2.6, 2.66, x + 3.1, 2.66, color=BLUE, lw=1.8)

box(s, 0.66, 4.16, 12.0, 0.78, fill=BLUE_SOFT, radius=0.12)
badge(s, 0.88, 4.34, 0.42, "→", fill=BLUE, color=WHITE, fsize=12)
txt(s, 1.5, 4.26, 10.9, 0.58,
    "Мысал: сканерленген PDF → OCR мәтіннің ішінен «Жеткізу мерзімі» сөзі табылады → құжат іздеу нәтижесінде шығады.",
    size=11.2, bold=True, color=BLUE_DARK, anchor=MSO_ANCHOR.MIDDLE)

ocr_stats = [
    ("5 формат", "PDF, PNG, JPG, GIF, WebP — құжат пен суреттер"),
    ("10 бет · 20 000 таңба", "PDF беттері мен OCR мәтінінің шектеуі"),
    ("200 DPI", "PDF бетін растрлау дәлдігі; мәтіндік қабат болса OCR қажет емес"),
]
for i, (t, b) in enumerate(ocr_stats):
    x = 0.66 + i * 4.07
    card(s, x, 5.32, 3.86, 1.32, fill=CARD, shadow=False)
    txt(s, x + 0.24, 5.48, 3.4, 0.34, t, size=16, bold=True, color=BLUE_DARK)
    txt(s, x + 0.24, 5.9, 3.4, 0.55, b, size=9.7, color=MUTED, spacing=1.08)
notes(s, "OCR PDF және суреттердегі мәтінді таниды (RapidOCR, 200 DPI, 10 бет, 20 000 таңба). Танылған мәтін құжат іздеуіне қосылады, сондықтан сканерленген құжат ішінен де іздеуге болады.")

# ===========================================================================
# 10. Incoming and outgoing correspondence
# ===========================================================================
s = base("ХАТ-ХАБАР", "Кіріс және шығыс хат-хабар: тіркеуден бақылауға дейін", 10)
for col, (label, color, softc) in enumerate([("КІРІС ХАТ", BLUE_DARK, BLUE_SOFT), ("ШЫҒЫС ХАТ", CYAN, CYAN_SOFT)]):
    x = 0.66 + col * 3.61
    card(s, x, 1.55, 3.4, 4.0, fill=CARD)
    chip(s, x + 0.24, 1.75, 1.5, 0.32, label, fill=softc, color=color, size=9)
    steps = (["Қабылдау", "Тіркеу", "Нөмір беру", "Орындаушыны белгілеу", "Мерзімді бақылау"]
             if col == 0 else
             ["Құжатты дайындау", "Тіркеу", "Нөмір беру", "Алушыны белгілеу", "Жіберу ақпаратын сақтау"])
    for i, st in enumerate(steps):
        cy = 2.3 + i * 0.61
        badge(s, x + 0.24, cy, 0.34, str(i + 1), fill=softc, color=color, fsize=9.5)
        txt(s, x + 0.72, cy + 0.02, 2.48, 0.3, st, size=11.2, bold=(i == 2), color=INK, anchor=MSO_ANCHOR.MIDDLE)
        if i < 4:
            box(s, x + 0.395, cy + 0.36, 0.02, 0.23, fill=RGBColor(0xC7, 0xD5, 0xE8), kind="rect")

pic(s, "incoming.png", 7.78, 1.55, 4.9, radius=14)

txt(s, 7.78, 4.78, 1.8, 0.24, "АВТОНОМІРЛЕУ", size=8.5, bold=True, color=MUTED)
card(s, 7.78, 5.04, 4.9, 0.78, fill=NAVY, border=NAVY, shadow=False)
txt(s, 7.98, 5.14, 4.55, 0.26, "ВХ-2026-0001   ·   ИСХ-2026-0003", size=12.5, bold=True, color=WHITE)
txt(s, 7.98, 5.43, 4.55, 0.24, "BEGIN IMMEDIATE транзакциясы · нөмір қайталанбайды", size=8.1, color=PALE)

mini = ["Тарих және статус", "Тіркемелер", "Хабарландырулар", "Мерзім бақылауы"]
for i, label in enumerate(mini):
    x = 7.98 + (i % 2) * 2.36
    y = 6.0 + (i // 2) * 0.4
    box(s, x, y, 2.22, 0.32, fill=BLUE_SOFT, radius=0.35)
    txt(s, x, y, 2.22, 0.32, label, size=8.6, bold=True, color=BLUE_DARK, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
notes(s, "Кіріс және шығыс хаттар бөлек тіркеледі. Нөмір автоматты түрде ВХ-ГГГГ-NNNN және ИСХ-ГГГГ-NNNN форматында беріледі. Жіберуші, алушы, орындаушы, мерзім, статус және тарих сақталады.")

# ===========================================================================
# 11. Contracts
# ===========================================================================
s = base("КЕЛІСІМШАРТТАР", "Келісімшарттар: мерзімді бақылау және ескертулер", 11)
card(s, 0.66, 1.55, 4.95, 5.06, fill=CARD)
chip(s, 0.92, 1.78, 1.55, 0.32, "ДГ-2026-015", fill=NAVY, color=WHITE, size=9.5, border=NAVY)
chip(s, 3.98, 1.78, 1.35, 0.32, "Действует", fill=GREEN_SOFT, color=GREEN, size=9.5)
txt(s, 0.92, 2.3, 4.4, 0.62, "Договор поставки\nоборудования", size=17, bold=True, color=INK, spacing=1.02)
rows11 = [
    ("Контрагент", "ТОО «Алма Тау»"),
    ("Жауапты қызметкер", "Айгерім Сәрсенова"),
    ("Қол қойылған күні", "15.01.2026"),
    ("Аяқталуы", "06.01.2027"),
    ("Сома", "12 500 000 ₸"),
]
for i, (k, v) in enumerate(rows11):
    cy = 3.12 + i * 0.43
    txt(s, 0.92, cy, 1.75, 0.26, k, size=9.3, color=MUTED)
    txt(s, 2.6, cy, 2.75, 0.26, v, size=10.3, bold=True, color=INK, align=PP_ALIGN.RIGHT)
    if i < 4:
        box(s, 0.92, cy + 0.32, 4.42, 0.01, fill=LINE, kind="rect")
box(s, 0.92, 5.45, 4.42, 0.7, fill=AMBER_SOFT, line=RGBColor(0xF2, 0xD3, 0x9B), radius=0.12)
txt(s, 1.12, 5.56, 4.0, 0.24, "!  Мерзімі 12 күннен кейін аяқталады", size=10.2, bold=True, color=AMBER)
txt(s, 1.12, 5.83, 4.0, 0.22, "Жақын мерзім туралы ескерту интерфейсте көрсетіледі", size=8.2, color=AMBER)
txt(s, 0.92, 6.28, 4.3, 0.22, "Демонстрациялық карточка · деректер ойдан алынған", size=7.8, color=MUTED)

chip(s, 5.85, 1.56, 2.2, 0.32, "12 күн · жақын", fill=AMBER_SOFT, color=AMBER, size=8.8)
chip(s, 8.15, 1.56, 2.2, 0.32, "25 күн · жақын", fill=AMBER_SOFT, color=AMBER, size=8.8)
chip(s, 10.45, 1.56, 2.2, 0.32, "−15 күн · өтіп кетті", fill=RED_SOFT, color=RED, size=8.8)
pic(s, "contracts.png", 5.85, 2.12, 6.8, radius=14)
txt(s, 5.85, 6.56, 6.8, 0.25, "Нақты интерфейс: «Договоры» бөлімі — сүзгілер, мерзім ескертулері және жауаптылар", size=8.5, color=MUTED)
notes(s, "Келісімшарттар: нөмір, контрагент, күндер, сома, валюта, жауапты тұлға және статус. Жүйе мерзімі жақындаған және өтіп кеткен келісімшарттар туралы ескерту береді; фильтрлер бар.")

# ===========================================================================
# 12. Approval workflow
# ===========================================================================
s = base("КЕЛІСУ ПРОЦЕСІ", "Келісу: кезекті, параллель және ашық тарих", 12)
flow12 = [
    (0.66, "1", "Дайындау", "Инициатор құжатты дайындайды және келісушілерді таңдайды"),
    (3.4, "2", "Жіберу", "Кезекті немесе параллель режим; бірнеше келісуші"),
    (6.24, "3", "Келісушілер", "Тек белсенді кезеңдегі келісуші шешім қабылдайды"),
]
for x, num, t, b in flow12:
    card(s, x, 1.58, 2.5, 1.62, fill=CARD)
    badge(s, x + 0.2, 1.76, 0.38, num, fill=BLUE_SOFT, color=BLUE_DARK, fsize=10.5)
    txt(s, x + 0.68, 1.78, 1.7, 0.3, t, size=13, bold=True, color=INK, anchor=MSO_ANCHOR.MIDDLE)
    txt(s, x + 0.2, 2.3, 2.1, 0.78, b, size=9.5, color=MUTED, spacing=1.12)
line(s, 3.18, 2.38, 3.38, 2.38, color=BLUE, lw=1.8)
line(s, 5.92, 2.38, 6.22, 2.38, color=BLUE, lw=1.8)

txt(s, 9.38, 1.36, 3.2, 0.22, "ШЕШІМ НҰСҚАЛАРЫ", size=8.5, bold=True, color=MUTED)
line(s, 8.76, 2.38, 9.34, 1.92, color=BLUE, lw=1.5, arrow=False)
decisions = [
    ("Мақұлдау", "келесі кезең немесе сәтті аяқталу", GREEN_SOFT, GREEN),
    ("Қабылдамау", "пікір міндетті түрде жазылады", RED_SOFT, RED),
    ("Қайта өңдеу", "құжат инициаторға қайтарылады", AMBER_SOFT, AMBER),
]
for i, (t, b, softc, strongc) in enumerate(decisions):
    cy = 1.62 + i * 0.66
    card(s, 9.36, cy, 3.3, 0.56, fill=softc, border=softc, shadow=False)
    box(s, 9.36, cy, 0.07, 0.56, fill=strongc, radius=0.5)
    txt(s, 9.56, cy + 0.07, 2.95, 0.22, t, size=10.8, bold=True, color=strongc)
    txt(s, 9.56, cy + 0.29, 2.95, 0.2, b, size=8.2, color=MUTED)

card(s, 0.66, 4.12, 12.0, 0.92, fill=NAVY, border=NAVY, shadow=False)
badge(s, 0.9, 4.3, 0.46, "4", fill=BLUE, color=WHITE, fsize=11)
txt(s, 1.55, 4.24, 10.8, 0.28, "Аяқталу", size=12.5, bold=True, color=WHITE)
txt(s, 1.55, 4.56, 10.8, 0.3, "Мәртебе жаңарады · тарих жазылады · хабарландыру жіберіледі · инициатор немесе әкімші маршрутты тоқтата алады", size=9.2, color=PALE)

bot12 = [
    ("Кезекті режим", "Келісушілер бірінен соң бірі: 1 → 2 → 3"),
    ("Параллель режим", "Барлық келісуші қатар шешім қабылдайды"),
    ("Ашық тарих", "Әр кезең, пікір, шешім және уақыт сақталады"),
]
for i, (t, b) in enumerate(bot12):
    x = 0.66 + i * 4.07
    card(s, x, 5.32, 3.86, 1.3, fill=CARD, shadow=False)
    txt(s, x + 0.24, 5.48, 3.4, 0.3, t, size=12.5, bold=True, color=BLUE_DARK)
    txt(s, x + 0.24, 5.84, 3.4, 0.5, b, size=9.8, color=MUTED, spacing=1.1)
notes(s, "Құжат келісуге жіберіледі: кезекті немесе параллель режим. Шешімдер: мақұлдау, қабылдамау (пікір міндетті) және қайта өңдеу. Тек белсенді кезеңдегі келісуші шешім қабылдайды, бәрі тарихта сақталады.")

# ===========================================================================
# 13. Organization and visibility scope
# ===========================================================================
s = base("ҰЙЫМДЫҚ ҚҰРЫЛЫМ", "Филиалдар, бөлімдер және көріну аймағы", 13)
# tree
box(s, 2.36, 1.58, 1.85, 0.5, fill=NAVY, radius=0.14)
txt(s, 2.36, 1.58, 1.85, 0.5, "Ұйым", size=11.5, bold=True, color=WHITE, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
line(s, 3.285, 2.08, 3.285, 2.3, color=RGBColor(0x9D, 0xB9, 0xE8), lw=1.3, arrow=False)
line(s, 1.98, 2.3, 4.86, 2.3, color=RGBColor(0x9D, 0xB9, 0xE8), lw=1.3, arrow=False)
line(s, 1.98, 2.3, 1.98, 2.48, color=RGBColor(0x9D, 0xB9, 0xE8), lw=1.3, arrow=False)
line(s, 4.86, 2.3, 4.86, 2.48, color=RGBColor(0x9D, 0xB9, 0xE8), lw=1.3, arrow=False)
card(s, 0.66, 2.48, 2.65, 0.56, fill=CARD, shadow=False)
txt(s, 0.86, 2.58, 2.3, 0.36, "Алматы филиалы", size=11.2, bold=True, color=INK, anchor=MSO_ANCHOR.MIDDLE)
card(s, 3.78, 2.48, 2.2, 0.56, fill=CARD, shadow=False)
txt(s, 3.96, 2.58, 1.9, 0.36, "Астана филиалы", size=11.2, bold=True, color=INK, anchor=MSO_ANCHOR.MIDDLE)
line(s, 1.98, 3.04, 1.98, 3.3, color=RGBColor(0x9D, 0xB9, 0xE8), lw=1.3, arrow=False)
deps = [(0.66, 3.32, "IT-бөлімі"), (0.66, 3.92, "Қаржы бөлімі"), (3.78, 3.32, "Сату бөлімі")]
for x, y, name in deps:
    card(s, x, y, 2.5 if x < 2 else 2.2, 0.5, fill=BLUE_SOFT, border=RGBColor(0xC9, 0xDA, 0xF8), shadow=False)
    txt(s, x + 0.18, y, 2.25 if x < 2 else 1.95, 0.5, name, size=10.5, bold=True, color=BLUE_DARK, anchor=MSO_ANCHOR.MIDDLE)
emps = [("Айгерім", "editor · IT-бөлімі"), ("Дастан", "editor · Қаржы бөлімі"), ("Мадина", "viewer · Сату бөлімі")]
for i, (name, role) in enumerate(emps):
    x = 0.66 + i * 1.9
    card(s, x, 4.9, 1.78, 0.86, fill=CARD, shadow=False)
    box(s, x + 0.14, 5.06, 0.44, 0.44, fill=BLUE_SOFT, kind="oval")
    txt(s, x + 0.14, 5.06, 0.44, 0.44, name[0], size=10, bold=True, color=BLUE_DARK, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    txt(s, x + 0.66, 5.02, 1.05, 0.22, name, size=9.3, bold=True, color=INK)
    txt(s, x + 0.66, 5.27, 1.07, 0.42, role, size=7.0, color=MUTED, spacing=1.0)
chip(s, 0.66, 6.08, 5.32, 0.34, "Басшыларды тағайындау · қызметкер профилі · филиал/бөлім байланысы", fill=SOFT, color=SLATE, size=8.2, border=LINE)

# visibility scope right
txt(s, 6.45, 1.56, 5.9, 0.26, "КӨРІНУ АЙМАҒЫ (API ДЕҢГЕЙІНДЕ)", size=9, bold=True, color=MUTED)
scope = [
    ("Әкімші немесе филиалсыз пайдаланушы", "Барлық құжаттар", BLUE, BLUE_SOFT),
    ("Филиал басшысы немесе филиал қызметкері", "Тек өз филиалының құжаттары", BLUE, CARD),
    ("Бөлім қызметкері", "Өз бөлімі + бөлімсіз құжаттар", CYAN, CARD),
    ("Бөгде құжаттар", "404 / 403 — қолжетімсіз", AMBER, AMBER_SOFT),
]
for i, (label, val, strongc, fillc) in enumerate(scope):
    cy = 1.88 + i * 1.06
    card(s, 6.45, cy, 6.21, 0.9, fill=fillc, shadow=False)
    box(s, 6.45, cy, 0.08, 0.9, fill=strongc, radius=0.5)
    txt(s, 6.72, cy + 0.14, 5.65, 0.24, label, size=9.8, bold=True, color=INK)
    txt(s, 6.72, cy + 0.44, 5.65, 0.3, val, size=12.3, bold=True, color=strongc)
txt(s, 6.45, 6.28, 6.2, 0.38, "Аймақ барлық эндпоинтте қолданылады: тізім, статистика, дашборд, аналитика, мұрағат, хат-хабар, келісімшарттар, келісу, хабарландырулар.", size=8.6, color=MUTED, spacing=1.05)
notes(s, "Ұйымдық құрылым: филиалдар, бөлімдер, басшылар және қызметкерлер. Көріну аймағы API деңгейінде шектеледі: әкімші бәрін көреді, филиал қызметкері — өз филиалын, бөлім қызметкері — өз бөлімін және бөлімсіз құжаттарды.")

# ===========================================================================
# 14. Roles and permissions
# ===========================================================================
s = base("ПАЙДАЛАНУШЫЛАР РӨЛДЕРІ", "Рөлдер мен құқықтар: қолжетімділік серверде тексеріледі", 14)
card(s, 0.66, 1.55, 7.3, 4.35, fill=CARD)
box(s, 0.66, 1.55, 7.3, 0.56, fill=NAVY, radius=0.08)
heads = [("РӨЛ", 0.9, 1.4), ("ҚҰЖАТТАР", 2.45, 1.75), ("ТІРКЕМЕЛЕР", 4.25, 1.75), ("ПАЙДАЛАНУШЫЛАР", 6.02, 1.75)]
for label, x, w in heads:
    txt(s, x, 1.55, w, 0.56, label, size=8.8, bold=True, color=PALE, anchor=MSO_ANCHOR.MIDDLE)
rows14 = [
    ("admin", "Әкімші", "Барлық әрекеттер", "Барлық әрекеттер", "Басқару"),
    ("editor", "Редактор", "Көру, қосу, өңдеу, жою", "Көру, жүктеу, қосу, жою", "—"),
    ("viewer", "Тек қарау", "Тек көру", "Көру, жүктеу", "—"),
]
for i, (role, kz, d1, d2, d3) in enumerate(rows14):
    cy = 2.26 + i * 1.08
    if i % 2 == 1:
        box(s, 0.8, cy, 7.02, 0.94, fill=SOFT, radius=0.08)
    txt(s, 0.9, cy + 0.14, 1.4, 0.24, role, size=12.5, bold=True, color=BLUE_DARK)
    txt(s, 0.9, cy + 0.44, 1.4, 0.22, kz, size=8.4, color=MUTED)
    for j, val in enumerate([d1, d2, d3]):
        cx = [2.45, 4.25, 6.02][j]
        cw = [1.7, 1.7, 1.6][j]
        if val == "—":
            box(s, cx, cy + 0.26, 0.7, 0.34, fill=RED_SOFT, radius=0.35)
            txt(s, cx, cy + 0.26, 0.7, 0.34, "—", size=10, bold=True, color=RED, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
        else:
            txt(s, cx, cy + 0.12, cw, 0.72, val, size=9.8, color=INK, anchor=MSO_ANCHOR.MIDDLE, spacing=1.05)
    if i < 2:
        box(s, 0.9, cy + 0.98, 6.8, 0.01, fill=LINE, kind="rect")

txt(s, 0.66, 6.06, 7.3, 0.24, "✓  Құқықтар әр сұраныста серверде тексеріледі; рөл өзгерісі ашық сессияларға бірден қолданылады.", size=8.8, color=INK)
txt(s, 0.66, 6.34, 7.3, 0.24, "•  Публикалық тіркелу жоқ: бірінші әкімші create_admin.py арқылы жасалады.", size=8.8, color=MUTED)
txt(s, 0.66, 6.62, 7.3, 0.24, "•  Әкімші өз рөлін өзгерте алмайды немесе өз аккаунтын жоя алмайды.", size=8.8, color=MUTED)

pic(s, "users.png", 8.18, 1.55, 4.46, radius=14)
card(s, 8.18, 4.34, 4.46, 2.12, fill=CARD, shadow=False)
txt(s, 8.42, 4.5, 4.0, 0.26, "РӨЛДЕРДІ БАСҚАРУ", size=8.8, bold=True, color=BLUE)
txt(s, 8.42, 4.8, 4.0, 0.3, "3 рөл  ·  басқару тек әкімшіде", size=13.5, bold=True, color=INK)
txt(s, 8.42, 5.2, 4.0, 0.95,
    "Әкімші пайдаланушы қосады, рөлін өзгертеді, сессияларын қайтарады немесе жояды. Пайдаланушылар бөлімі тек әкімшіге көрінеді.",
    size=9.2, color=MUTED, spacing=1.14)
notes(s, "Үш рөл бар: admin — толық басқару, editor — құжаттармен жұмыс, viewer — тек көру. Құқықтар серверде тексеріледі, интерфейсте кнопкаларды жасыру жеткіліксіз. Публикалық тіркелу жоқ.")

# ===========================================================================
# 15. Security
# ===========================================================================
s = base("ҚАУІПСІЗДІК", "Қауіпсіздік: қабатты қорғаныс", 15)
sec = [
    ("01", "Парольдер", "PBKDF2-HMAC-SHA256 · 200 000 итерация · бірегей тұз", BLUE_SOFT, BLUE_DARK),
    ("02", "Сессиялар", "8 сағат TTL · серверде тек SHA-256 хеш · мерзімі өткен жойылады", BLUE_SOFT, BLUE_DARK),
    ("03", "Cookie қорғанысы", "HttpOnly · SameSite=Lax · Secure (HTTPS үшін)", BLUE_SOFT, BLUE_DARK),
    ("04", "CSRF қорғанысы", "Origin / Referer тексеру · PUBLIC_ORIGIN · reverse proxy", CYAN_SOFT, CYAN),
    ("05", "Кіру лимиті", "15 минутта 5 сәтсіз әрекет → 429 · атомарды есеп", BLUE_SOFT, BLUE_DARK),
    ("06", "Рөлдер мен аймақ", "Серверлік тексеру · филиал/бөлім изоляциясы", BLUE_SOFT, BLUE_DARK),
    ("07", "Деректер", "Pydantic валидациясы · параметрленген SQL · транзакциялар", BLUE_SOFT, BLUE_DARK),
    ("08", "Тіркемелер", "Ақ тізім · 10 МиБ · SHA-256 · path traversal қорғанысы", CYAN_SOFT, CYAN),
    ("09", "Сессия басқару", "Шығу · сессияларды қайтару · құпиясөз ауыстырғанда басқалары жойылады", BLUE_SOFT, BLUE_DARK),
]
for i, (num, t, b, softc, strongc) in enumerate(sec):
    x = 0.66 + (i % 3) * 4.07
    y = 1.55 + (i // 3) * 1.62
    card(s, x, y, 3.86, 1.46, fill=CARD, shadow=False)
    badge(s, x + 0.22, y + 0.2, 0.38, num, fill=softc, color=strongc, fsize=9.5)
    txt(s, x + 0.72, y + 0.2, 2.95, 0.3, t, size=11.8, bold=True, color=INK, anchor=MSO_ANCHOR.MIDDLE)
    txt(s, x + 0.22, y + 0.7, 3.42, 0.65, b, size=9.3, color=MUTED, spacing=1.12)
box(s, 0.66, 6.48, 12.0, 0.38, fill=NAVY, radius=0.14)
txt(s, 0.9, 6.48, 11.55, 0.38,
    "Desktop: Bearer токені тек жадында  ·  Web: токен JavaScript-ке қолжетімсіз  ·  Деректер: documents.db және storage/",
    size=8.8, color=PALE, anchor=MSO_ANCHOR.MIDDLE)
notes(s, "Қауіпсіздік: PBKDF2 200 000 итерация, сессия токенінің хеші, HttpOnly cookie, SameSite=Lax, CSRF Origin/Referer тексеруі, кіру лимиті (5 әрекет / 15 минут), серверлік рөлдік тексеру, Pydantic, параметрленген SQL, транзакциялар, тіркемелердің кеңейтімі мен көлемін тексеру, SHA-256.")

# ===========================================================================
# 16. Limitations and production readiness
# ===========================================================================
s = base("ШЕКТЕУЛЕР ЖӘНЕ ДАМУ", "Ашық шектеулер және өндірістік дайындық", 16)
card(s, 0.66, 1.55, 5.86, 4.92, fill=CARD)
chip(s, 0.94, 1.8, 2.15, 0.34, "ҚАЗІРГІ ШЕКТЕУЛЕР", fill=AMBER_SOFT, color=AMBER, size=8.8)
lim = [
    ("Жергілікті орта", " — сервер 127.0.0.1 үшін бапталған, сыртқы қолжетімділік жоқ"),
    ("Жадтағы шектеуіш", " — қайта іске қосқанда қалпына келеді, бірнеше процесс арасында ортақ емес"),
    ("Антивирус жоқ", " — тіркеме мазмұны антивируспен тексерілмейді"),
    ("TOCTOU тәуекелі", " — SHA-256 тексеруі мен файлды беру бөлек орындалады"),
    ("Уақыт айырмашылығы", " — кіру жауабы логиннің бар-жоғына қарай өзгеше болуы мүмкін"),
]
cy = 2.4
for lead, rest in lim:
    box(s, 0.98, cy + 0.08, 0.26, 0.26, fill=AMBER_SOFT, kind="oval")
    txt(s, 0.98, cy + 0.08, 0.26, 0.26, "!", size=9, bold=True, color=AMBER, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    tb = s.shapes.add_textbox(Inches(1.4), Inches(cy), Inches(4.85), Inches(0.7))
    tf = tb.text_frame; tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    p = tf.paragraphs[0]; p.line_spacing = 1.08
    r0 = p.add_run(); r0.text = lead; r0.font.size = Pt(10.5); r0.font.bold = True; r0.font.color.rgb = INK; r0.font.name = FONT
    r1 = p.add_run(); r1.text = rest; r1.font.size = Pt(9.4); r1.font.color.rgb = MUTED; r1.font.name = FONT
    cy += 0.76

card(s, 6.76, 1.55, 5.9, 4.92, fill=CARD)
chip(s, 7.04, 1.8, 2.45, 0.34, "ӨНДІРІСТІК ОРТАҒА ДЕЙІН", fill=BLUE_SOFT, color=BLUE_DARK, size=8.8)
need = [
    ("TLS / HTTPS", " — DOCUMENT_MANAGER_COOKIE_SECURE=true қосу"),
    ("Ортақ Rate Limiter", " — бірнеше процесс үшін ортақ қойма (мысалы, Redis)"),
    ("Антивирустық тексеру", " — жүктелетін файлдарды тексеру"),
    ("Reverse Proxy", " — forwarded-заголовоктарды дұрыс баптау"),
    ("Серверлік орналастыру", " — бақылау, резервтік көшірме, жаңарту тәртібі"),
]
cy = 2.4
for lead, rest in need:
    box(s, 7.08, cy + 0.08, 0.26, 0.26, fill=BLUE_SOFT, kind="oval")
    txt(s, 7.08, cy + 0.08, 0.26, 0.26, "→", size=9, bold=True, color=BLUE_DARK, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    tb = s.shapes.add_textbox(Inches(7.5), Inches(cy), Inches(4.9), Inches(0.7))
    tf = tb.text_frame; tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    p = tf.paragraphs[0]; p.line_spacing = 1.08
    r0 = p.add_run(); r0.text = lead; r0.font.size = Pt(10.5); r0.font.bold = True; r0.font.color.rgb = INK; r0.font.name = FONT
    r1 = p.add_run(); r1.text = rest; r1.font.size = Pt(9.4); r1.font.color.rgb = MUTED; r1.font.name = FONT
    cy += 0.76

box(s, 0.66, 6.62, 12.0, 0.34, fill=SOFT, radius=0.14)
txt(s, 0.9, 6.62, 11.6, 0.34,
    "ҚОРЫТЫНДЫ: жүйе локальді корпоративтік ортада жұмыс істеуге дайын; өндірістік ортаға шығару қосымша қадамдарды талап етеді.",
    size=8.7, bold=True, color=SLATE, anchor=MSO_ANCHOR.MIDDLE)
notes(s, "Шектеулерді жасырмаймыз: жүйе 127.0.0.1 үшін бапталған, жадтағы шектеуіш қайта іске қосқанда қалпына келеді, антивирус жоқ, TOCTOU тәуекелі бар. Өндіріске дейін TLS, ортақ rate limiter, антивирус, reverse proxy және серверлік орналастыру қажет.")

# ===========================================================================
# 17. Web vs Desktop
# ===========================================================================
s = base("ЕКІ ИНТЕРФЕЙС", "Web және Desktop: бір API, әртүрлі жұмыс тәсілі", 17)
for side, (label, color, softc) in enumerate([("DESKTOP · TKINTER", BLUE_DARK, BLUE_SOFT), ("WEB · HTML / CSS / JS", CYAN, CYAN_SOFT)]):
    x = 0.66 + side * 6.1
    card(s, x, 1.55, 5.9, 5.05, fill=CARD)
    chip(s, x + 0.24, 1.74, 2.3, 0.32, label, fill=softc, color=color, size=8.6)
    if side == 0:
        pic(s, "desktop_wide.png", x + 0.24, 2.2, 5.42, radius=12)
        desc = "Tkinter кестесі, іздеу және диалогтар. --local режимі SQLite-пен тікелей жұмыс істейді; консоль: --console."
        feats = ["Tkinter кестесі және іздеу", "Bearer токені жадында", "--local: SQLite тікелей", "--console режимі"]
    else:
        pic(s, "documents_wide.png", x + 0.24, 2.2, 5.42, radius=12)
        desc = "11 бөлім, дашборд, графиктер, OCR, келісу және аналитика. Cookie сессиясы, CSRF қорғанысы, 3 тіл және 2 тақырып."
        feats = ["11 бөлім және дашборд", "Cookie сессиясы + CSRF", "3 тіл · 2 тақырып", "OCR · келісу · аналитика"]
    txt(s, x + 0.24, 5.18, 5.42, 0.52, desc, size=8.8, color=MUTED, spacing=1.12)
    for j, f in enumerate(feats):
        fx = x + 0.24 + (j % 2) * 2.76
        fy = 5.86 + (j // 2) * 0.39
        box(s, fx, fy, 2.64, 0.31, fill=SOFT, radius=0.35)
        txt(s, fx, fy, 2.64, 0.31, f, size=8.2, bold=True, color=SLATE, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
box(s, 0.66, 6.74, 12.0, 0.3, fill=NAVY, radius=0.14)
txt(s, 0.9, 6.74, 11.6, 0.3, "ОРТАҚ: REST API /api/v1  ·  бірдей құқықтар мен көріну аймағы  ·  бірдей SQLite деректері", size=8.4, bold=True, color=PALE, anchor=MSO_ANCHOR.MIDDLE)
notes(s, "Desktop (Tkinter және консоль) пен Web бір /api/v1 арқылы жұмыс істейді. Desktop --local режимінде SQLite-пен тікелей жұмыс істей алады. Web-та 11 бөлім, 3 тіл, екі тақырып, OCR және аналитика бар.")

# ===========================================================================
# 18. Analytics and reports
# ===========================================================================
s = base("ЕСЕПТЕР МЕН АНАЛИТИКА", "Шешім қабылдауға арналған аналитика", 18)
pic(s, "analytics.png", 0.66, 1.55, 8.05, radius=14)
card(s, 8.95, 1.55, 3.71, 3.55, fill=CARD, shadow=False)
items18 = [
    ("7 график", "айлық динамика, филиал, бөлім, санат, мәртебе, келісу, белсенділік"),
    ("Сүзгілер", "кезең, филиал және бөлім бойынша"),
    ("Көрсеткіштер", "құжат, кіріс/шығыс, келісімшарт, мақұлдау, орташа уақыт"),
    ("Деректер көзі", "тек SQLite жазбалары; демонстрациялық мәндер"),
]
cy = 1.72
for i, (t, b) in enumerate(items18):
    txt(s, 9.15, cy, 3.3, 0.24, t, size=11, bold=True, color=BLUE_DARK)
    txt(s, 9.15, cy + 0.25, 3.3, 0.5, b, size=8.8, color=MUTED, spacing=1.08)
    cy += 0.83
card(s, 8.95, 5.28, 3.71, 1.48, fill=CARD, shadow=False)
txt(s, 9.15, 5.42, 3.3, 0.24, "ЭКСПОРТ", size=8.6, bold=True, color=MUTED)
box(s, 9.15, 5.74, 1.55, 0.62, fill=BLUE_SOFT, radius=0.12)
txt(s, 9.15, 5.78, 1.55, 0.28, "XLSX", size=15, bold=True, color=BLUE_DARK, align=PP_ALIGN.CENTER)
txt(s, 9.15, 6.07, 1.55, 0.2, "Excel · OpenPyXL", size=7.2, color=MUTED, align=PP_ALIGN.CENTER)
box(s, 10.9, 5.74, 1.55, 0.62, fill=CYAN_SOFT, radius=0.12)
txt(s, 10.9, 5.78, 1.55, 0.28, "PDF", size=15, bold=True, color=CYAN, align=PP_ALIGN.CENTER)
txt(s, 10.9, 6.07, 1.55, 0.2, "FPDF2 · кириллица", size=7.2, color=MUTED, align=PP_ALIGN.CENTER)
txt(s, 0.66, 6.84, 8.05, 0.22, "Нақты интерфейс: «Отчётность и аналитика» бөлімі · демонстрациялық деректер", size=8.2, color=MUTED)
notes(s, "Аналитика нақты деректер базасынан құрылады: 7 график, кезең/филиал/бөлім сүзгісі, негізгі көрсеткіштер және Excel/PDF экспорты.")

# ===========================================================================
# 19. Key numbers
# ===========================================================================
s = base("КӨРСЕТКІШТЕР", "DocumentManager сандармен", 19)
# big 231 card
box(s, 0.66, 1.55, 5.72, 1.55, fill=GREEN_SOFT, line=RGBColor(0xB7, 0xE4, 0xD0), radius=0.09, shadow=True)
txt(s, 0.98, 1.72, 2.1, 0.9, "231", size=48, bold=True, color=GREEN)
txt(s, 2.95, 1.8, 3.2, 0.3, "автоматты тест", size=14, bold=True, color=INK)
txt(s, 2.95, 2.14, 3.2, 0.25, "pytest -q → 231 passed", size=10, bold=True, color=GREEN)
txt(s, 2.95, 2.44, 3.2, 0.3, "101.91 секунд · барлығы сәтті өтті", size=8.8, color=MUTED)
stat_cards = [
    (6.53, 1.55, 2.87, 1.55, "71", "API маршруты", "/api/v1"),
    (9.55, 1.55, 2.87, 1.55, "16", "SQLite кестесі", "documents.db"),
    (0.66, 3.24, 2.835, 1.5, "11", "Web бөлімі", "негізгі навигация"),
    (3.645, 3.24, 2.835, 1.5, "19", "даму кезеңі", "барлығы аяқталды"),
    (6.63, 3.24, 2.835, 1.5, "3", "пайдаланушы рөлі", "admin · editor · viewer"),
    (9.615, 3.24, 2.835, 1.5, "3", "интерфейс тілі", "RU · KZ · ENG"),
    (0.66, 4.93, 2.835, 1.5, "14", "күндік график", "белсенділік"),
    (3.645, 4.93, 2.835, 1.5, "~21 000", "код жолы", "қосымша және тесттер"),
    (6.63, 4.93, 2.835, 1.5, "612+", "аударма тіркесі", "RU / KZ / ENG"),
    (9.615, 4.93, 2.835, 1.5, "8 сағат", "сессия уақыты", "TTL · қауіпсіздік"),
]
for x, y, w, h, val, label, sub in stat_cards:
    card(s, x, y, w, h, fill=CARD, shadow=False)
    box(s, x, y + 0.22, 0.055, 0.5, fill=BLUE, radius=0.5)
    txt(s, x + 0.22, y + 0.14, w - 0.35, 0.55, val, size=29, bold=True, color=BLUE_DARK)
    txt(s, x + 0.22, y + 0.76, w - 0.35, 0.26, label, size=10.6, bold=True, color=INK)
    txt(s, x + 0.22, y + 1.05, w - 0.35, 0.26, sub, size=8.4, color=MUTED)
txt(s, 0.66, 6.62, 12.0, 0.24, "Барлық көрсеткіштер жобаның нақты нәтижелері мен тестілеу есебінен алынды.", size=8.7, color=MUTED)
notes(s, "Негізгі көрсеткіштер: 231 автоматты тест (101.91 с), 71 API маршруты, 16 SQLite кестесі, 11 Web бөлімі, 19 даму кезеңі, 3 рөл, 3 тіл, 14 күндік график, шамамен 21 000 жол код, 612+ аударма тіркесі, 8 сағаттық сессия.")

# ===========================================================================
# 20. Testing
# ===========================================================================
s = base("ТЕСТІЛЕУ", "Сапа: 231 автоматты тест және оқшауланған деректер", 20)
card(s, 0.66, 1.55, 7.06, 4.8, fill=CARD)
txt(s, 0.94, 1.72, 5.5, 0.24, "ТЕСТ ЖИЫНТЫҒЫ  ·  САНЫ", size=8.8, bold=True, color=MUTED)
suites = [
    ("test_app.py", 61), ("test_stage52_security.py", 43), ("test_auth.py", 39),
    ("test_attachments.py", 38), ("test_desktop_api_client.py", 18), ("test_enterprise.py", 13),
    ("test_api.py", 10), ("test_web.py", 7), ("test_web_race.py", 2),
]
for i, (name, count) in enumerate(suites):
    cy = 2.08 + i * 0.455
    txt(s, 0.94, cy, 2.25, 0.22, name, size=8.8, bold=True, color=INK)
    box(s, 3.25, cy + 0.055, 2.5, 0.12, fill=SOFT, kind="round", radius=0.5)
    box(s, 3.25, cy + 0.055, max(0.1, 2.5 * count / 61), 0.12, fill=BLUE, kind="round", radius=0.5)
    txt(s, 5.88, cy - 0.01, 1.45, 0.22, f"{count}", size=9.5, bold=True, color=BLUE_DARK, align=PP_ALIGN.RIGHT)

test_cards = [
    ("ОҚШАУЛАУ", "Уақытша деректер қоры мен storage; жұмыс documents.db өзгермейді. FastAPI TestClient серверсіз жұмыс істейді."),
    ("ҚАМТУ", "API, авторизация, рөлдер, cookie/CSRF, кіру лимиті, тіркемелер, миграциялар, Desktop клиенті, Web-разметка, гонкалар."),
    ("ҚҰРАЛДАР", "Pytest, unittest (61 тест), FastAPI TestClient, Node.js сценарийлері (орнатылмаса өткізіледі), 240 құжаттық жүктеме сынағы."),
]
for i, (t, b) in enumerate(test_cards):
    cy = 1.73 + i * 1.57
    card(s, 7.98, cy, 4.67, 1.43, fill=CARD, shadow=False)
    txt(s, 8.22, cy + 0.16, 4.15, 0.24, t, size=8.6, bold=True, color=BLUE)
    txt(s, 8.22, cy + 0.46, 4.15, 0.85, b, size=8.8, color=MUTED, spacing=1.1)
box(s, 0.66, 6.5, 12.0, 0.4, fill=GREEN_SOFT, line=RGBColor(0xB7, 0xE4, 0xD0), radius=0.14)
txt(s, 0.92, 6.5, 11.5, 0.4, "pytest -q  →  231 passed in 101.91s   ·   61 unittest + 170 pytest", size=10, bold=True, color=GREEN, anchor=MSO_ANCHOR.MIDDLE)
notes(s, "Тестілеу: 231 тест сәтті өтті (101.91 с). 61 тест test_app.py ішінде, 170 тест tests/ ішінде. Тесттер уақытша база мен storage пайдаланады, жұмыс деректерін өзгертпейді.")

# ===========================================================================
# 21. Development timeline
# ===========================================================================
s = base("ДАМУ ЖОЛЫ", "19 кезең: негізден корпоративтік жүйеге дейін", 21)
phases = [
    ("1–9", "Негізгі функционал", "Жобалау, SQLite, CRUD, іздеу, GUI, қателер, тестілеу, құжаттама"),
    ("10–13", "API және клиенттер", "REST API, Web-клиент, авторизация, рөлдер, сессиялар, тіркемелер"),
    ("14–16", "Корпоративтік модульдер", "Корпоративтік Web, ұйымдық құрылым, хат-хабар, келісімшарттар"),
    ("17–19", "Келісу және есептілік", "Келісу, хабарландырулар, аналитика, Excel/PDF, құжаттама"),
]
box(s, 0.87, 2.23, 11.62, 0.035, fill=RGBColor(0xC9, 0xD6, 0xE7), kind="rect")
for i, (num, title, desc) in enumerate(phases):
    x = 0.66 + i * 3.04
    txt(s, x + 0.22, 1.56, 2.1, 0.5, num, size=23, bold=True, color=BLUE)
    box(s, x + 1.34, 2.16, 0.17, 0.17, fill=BLUE, kind="oval", line=CARD, lw=2.0)
    card(s, x, 2.48, 2.87, 2.15, fill=CARD, shadow=False)
    txt(s, x + 0.22, 2.66, 2.45, 0.5, title, size=12.2, bold=True, color=INK, spacing=1.02)
    txt(s, x + 0.22, 3.24, 2.45, 1.2, desc, size=9.3, color=MUTED, spacing=1.14)

chip(s, 0.66, 4.92, 4.0, 0.32, "ҚОСЫМША: OCR ЖӘНЕ RU / KZ / ENG", fill=CYAN_SOFT, color=CYAN, size=8.2)
txt(s, 10.0, 4.92, 2.66, 0.32, "Келесі кезеңдер — жоспарда", size=8.8, bold=True, color=MUTED, align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE)
future = ["TLS / HTTPS", "Ортақ Rate Limiter", "Антивирустық тексеру", "FTS5 толық мәтіндік іздеу",
          "Email / LDAP интеграциясы", "Электрондық қолтаңба", "PWA / мобильді", "PostgreSQL"]
for i, label in enumerate(future):
    x = 0.66 + (i % 4) * 3.04
    y = 5.38 + (i // 4) * 0.46
    box(s, x, y, 2.87, 0.36, fill=SOFT, line=RGBColor(0xC7, 0xD5, 0xE8), lw=0.9, radius=0.25, dash=MSO_LINE.DASH)
    txt(s, x, y, 2.87, 0.36, label, size=9.2, bold=True, color=SLATE, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
txt(s, 0.66, 6.42, 12.0, 0.24, "Жоспардағы бағыттар әлі іске асырылмаған; олар болашақ дамуға арналған.", size=8.5, color=MUTED)
notes(s, "19 кезең толық аяқталды: негізгі функционал, API және клиенттер, корпоративтік модульдер, келісу және есептілік. Болашақта TLS, ортақ rate limiter, антивирус, FTS5, интеграциялар, электрондық қолтаңба және PostgreSQL қосуға болады.")

# ===========================================================================
# 22. Final
# ===========================================================================
s = prs.slides.add_slide(BLANK)
s.background.fill.solid()
s.background.fill.fore_color.rgb = NAVY
box(s, 8.9, -1.9, 5.8, 5.8, fill=NAVY_2, kind="oval")
box(s, 11.1, 5.1, 3.3, 3.3, fill=NAVY_3, kind="oval")
box(s, 7.1, 2.25, 0.35, 0.35, fill=BLUE, kind="oval")
txt(s, 0.78, 1.25, 6.6, 0.3, "ҚОРЫТЫНДЫ", size=10.5, bold=True, color=RGBColor(0x93, 0xC5, 0xFD))
txt(s, 0.74, 1.72, 7.2, 0.9, "Назарларыңызға\nрахмет!", size=42, bold=True, color=WHITE, spacing=1.02)
txt(s, 0.78, 3.38, 6.5, 0.62, "DocumentManager — құжаттарды басқарудың жаңа тәсілі", size=17, color=RGBColor(0xDC, 0xE7, 0xFA), spacing=1.08)
box(s, 0.78, 4.22, 1.9, 0.05, fill=BLUE, kind="rect")
fin = [("231", "автотест"), ("71", "API маршруты"), ("19", "кезең")]
for i, (v, l) in enumerate(fin):
    x = 0.78 + i * 2.1
    box(s, x, 4.56, 1.86, 0.72, fill=NAVY_2, line=RGBColor(0x27, 0x3C, 0x62), radius=0.12)
    txt(s, x + 0.16, 4.64, 1.55, 0.29, v, size=17, bold=True, color=WHITE)
    txt(s, x + 0.16, 4.96, 1.55, 0.2, l, size=8.8, color=PALE)
box(s, 0.78, 5.72, 3.55, 0.88, fill=NAVY_2, line=RGBColor(0x27, 0x3C, 0x62), radius=0.14)
txt(s, 1.02, 5.86, 3.0, 0.2, "АВТОРЫ", size=8.2, bold=True, color=RGBColor(0x7F, 0xA8, 0xE8))
txt(s, 1.02, 6.1, 3.0, 0.32, "Жеңіс Алдияр", size=15, bold=True, color=WHITE)
pic(s, "dashboard.png", 7.62, 1.72, 4.95, radius=14, shadow=True)
card(s, 7.94, 4.9, 4.28, 0.62, fill=NAVY_2, border=RGBColor(0x2A, 0x40, 0x68), shadow=True)
txt(s, 8.16, 5.02, 3.9, 0.4, "Нақты жүйе  ·  Web + Desktop  ·  бір API", size=9.2, color=PALE, anchor=MSO_ANCHOR.MIDDLE)
txt(s, 0.78, 6.95, 8.0, 0.22, "DocumentManager  ·  Корпоративтік электрондық құжат айналымы жүйесі", size=8, color=RGBColor(0x6F, 0x86, 0xAD))
notes(s, "Қорытынды: жүйе толық циклді қамтиды, 231 тест сәтті өтті, 71 API маршруты және 19 кезең бар. Рахмет! Автор — Жеңіс Алдияр.")

prs.core_properties.title = "DocumentManager — Корпоративтік электрондық құжат айналымы жүйесі"
prs.core_properties.author = "Жеңіс Алдияр"
prs.core_properties.last_modified_by = "Жеңіс Алдияр"
prs.core_properties.subject = "DocumentManager"
prs.core_properties.comments = ""
import datetime as _dt
prs.core_properties.created = _dt.datetime(2026, 12, 24, 12, 0, 0)
prs.core_properties.modified = _dt.datetime(2026, 12, 25, 3, 0, 0)
prs.save(OUT)
print("Saved:", OUT, "slides:", len(prs.slides))




