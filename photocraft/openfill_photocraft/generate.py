# SPDX-License-Identifier: Apache-2.0
"""Generate: a picture from a description and optional reference images, made with one of the engine's own models.

The picture takes nothing from the document. With an image open it becomes a new layer: the whole
canvas, or the selection when there is one (the selection is the layer's mask). With no image open
it becomes a new image. Both panels start it as the job kind ``KIND`` and list the models whose
row carries ``CAPABILITY``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from itertools import pairwise

from openfill.config import row_visible
from openfill.remote_models import (
    DEV_ID,
    FLUX3_KLEIN_ID,
    H3_IMAGE_ID,
    IDEOGRAM46_BF16_ID,
    IDEOGRAM46_BF16_MAGIC_ID,
    IDEOGRAM46_INT8_ID,
    IDEOGRAM46_INT8_MAGIC_ID,
    MOSS_IMAGE_ID,
    QWEN21_FULL_ID,
    QWEN21_LIGHTNING_ID,
)

KIND = "generate"
CAPABILITY = "txt2img"
TITLE = "Generate"
AUTO = "openfill-auto-generate"
AUTO_TIP = (
    "For longer lettering and layouts, use plain Ideogram 4.6 Dev when available. "
    "Prefer FLUX 3 Klein for a short quoted phrase or general imagery. "
    "Check the Ideogram model’s usage terms before choosing Automatic."
)
PROMPT_NEEDED = "Describe the picture first."
# The setup card when the engine has models but none that can start from a description.
NO_MODELS_TITLE = "No model for Generate"
_NO_MODELS = "No model on this engine makes a picture from a description alone."
NO_MODELS = _NO_MODELS + " Install one in Manage Models, such as DreamShaper 8."
# On an existing ComfyUI server OpenFill installs nothing: the model has to be added there.
NO_MODELS_SERVER = _NO_MODELS + " Add one to that server's ComfyUI, for example FLUX 3 Klein or Qwen Image 2.1."
# The first model Generate offers: the quicker ones that draw well come before the slower ones.
# A model the artist picked stays picked while the engine still offers it.
# Ideogram 4.6 comes last: it is a model to pick for lettering and layout, and its licence is the narrowest.
PREFERRED = (
    FLUX3_KLEIN_ID,
    QWEN21_LIGHTNING_ID,
    H3_IMAGE_ID,
    QWEN21_FULL_ID,
    DEV_ID,
    MOSS_IMAGE_ID,
    IDEOGRAM46_INT8_ID,
    IDEOGRAM46_BF16_ID,
    IDEOGRAM46_INT8_MAGIC_ID,
    IDEOGRAM46_BF16_MAGIC_ID,
)


def no_models(remote: bool) -> list[str]:
    """The setup card's [title, text] when no model can start from a description."""
    return [NO_MODELS_TITLE, NO_MODELS_SERVER if remote else NO_MODELS]


def models(rows: Iterable[dict]) -> list[tuple[str, str]]:
    """(id, name) of the model rows Generate can run: ready on the engine, shown, and able to start from text."""
    return [
        (row["id"], row["name"])
        for row in rows
        if CAPABILITY in row.get("capabilities", ())
        and row.get("installed")
        and row.get("runnable")
        and not row.get("missing_models")
        and not row.get("missing_nodes")
        and row_visible(row, KIND)
    ]


def default_model(ids: Iterable[str], saved: str = "") -> str:
    """The model Generate starts with: the saved pick while it is offered, else the first preferred
    one, else the first offered ("" when there is none)."""
    ids = list(ids)
    if saved in ids:
        return saved
    return next((model for model in PREFERRED if model in ids), ids[0] if ids else "")


_PLAIN = (IDEOGRAM46_INT8_ID, IDEOGRAM46_BF16_ID)
_MAGIC = (IDEOGRAM46_INT8_MAGIC_ID, IDEOGRAM46_BF16_MAGIC_ID)
_TYPE = re.compile(
    r"\b(?:typography|typographic|lettering|wordmark|logotype|headlines?|subtitles?|slogans?|"
    r"captions?|infographics?|calligraphy|monograms?|typeset|letterpress|title cards?|"
    r"(?:book|magazine|album|comic|record) covers?|business cards?|posters?|flyers?|"
    r"(?:packaging|menu|label|layout|logo) design|(?:legible|readable|printed|exact|bold) (?:text|words?|type)|"
    r"(?:sign|label|banner|billboard|text|shirt|mug|wall|poster) (?:that )?"
    r"(?:reads?|says?|reading|saying|spells?|with the words?)|(?:write|spell|inscribe|print|says?|reads?)(?=\s*:))\b"
    r"|字體|字体|海报|海報|ポスター|タイポグラフィ"
)
_NEGATION = (
    r"\b(?:no|without|avoid|exclude|omit|free of|doesn['’]t (?:have|contain)|"
    r"(?:do not|don['’]t) (?:include|add|show|print|write|render|use))"
)
_NO_EXTRA = re.compile(
    _NEGATION + r"\s+(?:any\s+)?(?:extra|other|additional|more)\s+"
    r"(?:text|type|lettering|words?|letters?|writing|titles?|captions?|copy)\b"
)
_NO_TYPE = re.compile(
    _NEGATION
    + r"(?:\s+(?:visible|readable|legible|any|added|printed|extra|written|other|additional|a|the|single)){0,3}"
    r"\s+(?:text|type|lettering|copy|words?|letters?|typography|writing|posters?|titles?|captions?|logos?|signs?)\b"
    r"|\b(?:text|word|lettering|typography|type)[- ]free\b|\b(?:textless|wordless)\b"
)
_QUOTED = re.compile(
    r"„[^“”\n]{1,256}[“”]|『[^』\n]{1,256}』|"
    r""""[^"\n]{1,256}"|“[^”\n]{1,256}”|«[^»\n]{1,256}»|「[^」\n]{1,256}」"""
    r"|(?<!\w)'(?:[^'\n]|'(?=\w)){1,256}'(?!\w)|‘(?:[^’\n]|’(?=\w)){1,256}’(?!\w)"
)
_MULTILINE = re.compile(r"\b(?:(?:multi|two|three|four|[2-9])[ -]lines?|subtitles?|subheadings?)\b")
_DESIGN = re.compile(
    r"\b(?:layout|font|serif|typeface|line|lines|instructions|ticket|menu|price|number|barcode|"
    r"boarding pass|button|widget|display|screen|book jacket|ribbon|interface|letters|stationery|"
    r"graphic|brochure|invitation|postcard|chalkboard|headline|poster|masthead|credits|footer|"
    r"callout|notice|flier|greeting card|placard|stencil|typography|type|slogan|legend|subtitle)\b"
)
_PRINTED_ON = re.compile(
    r"\b(?:signs?|banners?|billboards?|logos?|labels?|labell?ed|slogans?|reads?|says?|titles?|headings?|"
    r"spells?|words?|text|phrases?|writing|written|embroidered|printed|inscribed|engraved|"
    r"painted on|write|print|inscribe|spell|titled)\b"
)
_COPY = re.compile(
    r"\b(?:text|wording|inscription|title|heading)\s*:\s*\S"
    r"|(?:^|[.,!]\s*)(?:please )?(?:write|inscribe|spell|engrave)\s+(?!a |an |the )\w+"
)
_NO_TYPE_LIST = re.compile(
    r"\b(?:no|without|avoid|exclude|omit|free of)\s+(?:any\s+)?"
    r"(?:(?:logos?|watermarks?|signs?|symbols?|signatures?|numbers?|marks?|icons?)"
    r"(?:\s*,\s*(?:(?:or|and)\s+)?|\s+(?:or|and)\s+)){1,6}"
    r"(?:text|copy|words?|letters?|lettering|type|typography|captions?|writing|titles?)\b"
)
_NO_MARK = re.compile(
    r"\b(?:no|without|avoid|exclude|omit)\s+(?:any\s+)?(?:logos?|signs?|watermarks?)"
    r"(?:\s+(?:or|and)\s+(?:logos?|signs?|watermarks?))*\b"
    r"(?!\s+(?:or|and)\s+(?:text|words?|lettering|type))"
)


_PHOTO = re.compile(r"\b(?:photo|photograph(?:ed|ic|y)?|photorealistic|realistic|snapshot)\b")
_LAYOUT = re.compile(r"\b(?:posters?|covers?|layouts?|infographics?|headlines?|menus?|postcards?|flyers?|taglines?)\b")
_SET_TYPE = re.compile(
    r"\b(?:book spines?|(?:vertical|rotated) (?:\w+ )?(?:text|titles?|type|lettering)|"
    r"(?:widely|tightly|loosely)[ -]spaced (?:\w+ ){0,2}(?:type|letters?|text|lettering)|"
    r"(?:type|text|letters?|capitals|lettering|words?) (?:that )?(?:follows?|following|along) "
    r"(?:(?:a|an|the) )?(?:arc|curve))\b"
)
_PRINT_FACE = re.compile(r"\b(?:labels?|labell?ed|displays?|boards?|digital|printed|engraved)\b")
_PACKAGED = re.compile(r"\b(?:jars?|bottles?|tins?|cartons?|canisters?|pouch(?:es)?|packages?|packaging)\b")
_SCRIPT = re.compile(r"\b(?:hand[ -]?(?:painted|lettered|written)|calligraph\w*|script|brush|cursive)\b")


def _simple_copy(literal: str) -> bool:
    """Keep compact marks and familiar date, price and time formats on the general model."""
    literal = literal.strip()
    if len(literal) <= 3 and literal.isalpha() and all(unicodedata.east_asian_width(c) == "W" for c in literal):
        return True
    if re.fullmatch(r"[$€£]?\d+(?:[.:/]\d+)+|(?:[Nn][Oo]\.?|№) ?[0-9]{1,3}", literal):
        return True
    if len(literal) >= 28 or len(literal.split()) >= 5 or re.search(r"%|\s[&+]\s|\d\d", literal):
        return False
    return not any(not ch.isascii() and (ch.isalpha() or unicodedata.combining(ch)) for ch in literal)


def _short_latin_label(literal: str) -> bool:
    """Allow accents on a short printed name. Keep mixed scripts and codes on the specialist."""
    if len(literal) >= 28:
        return False
    plain = "".join(c for c in unicodedata.normalize("NFD", literal) if not unicodedata.combining(c))
    return bool(re.fullmatch(r"[a-zA-Z]+(?: [a-zA-Z]+)?", plain))


def _capital_list(words, matches) -> bool:
    """A single list of capitals, unlike separate instructions about each object in a photo."""
    if not all(m[0][1:-1].isupper() for m in matches):
        return False
    return all(words[a.end() : b.start()].strip(" ,").casefold() in ("", "and", "&") for a, b in pairwise(matches))


def lettering(prompt: str, *, include_short: bool = True) -> bool:
    """Detect an instruction to render type. A quoted subject or a painting's name alone isn't one."""
    words = " ".join(prompt.split())
    # Never interpret the requested copy as instructions, including e.g. a sign reading “NO TEXT”.
    context, quoted = _QUOTED.subn(" ", words)
    # Only fold the instructions. Folding the literal can turn ß into plain ss.
    context = _NO_EXTRA.sub(" ", context.casefold())
    if _NO_TYPE_LIST.search(context):
        return False
    # "No logo or watermark" does not cancel a request to spell the shop name.
    context = _NO_MARK.sub(" ", context)
    if _NO_TYPE.search(context) or re.search(r"(?:不要文字|无文字|無文字|文字なし)", context):
        return False
    if not (
        _TYPE.search(context)
        or _COPY.search(context)
        or (quoted and (_PRINTED_ON.search(context) or _DESIGN.search(context)))
    ):
        return False
    if include_short or not quoted or _MULTILINE.search(context) or _SET_TYPE.search(context):
        return True
    photo = _PHOTO.search(context) and not _LAYOUT.search(context)
    if quoted == 1:
        literal = _QUOTED.search(words)[0][1:-1].strip()
        if photo and _PRINT_FACE.search(context) and not _SCRIPT.search(context) and _short_latin_label(literal):
            # Klein can add invented small print below an accented product name.
            # Keep the scene advantage on capital labels and ordinary printed names.
            return not literal.isascii() and not literal.isupper() and bool(_PACKAGED.search(context))
        return not _simple_copy(literal)
    if quoted >= 3 and photo:
        matches = list(_QUOTED.finditer(words))
        if not _capital_list(words, matches):
            return not all(_simple_copy(m[0][1:-1]) for m in matches)
    return True


def offered(ids: Iterable[str]) -> bool:
    """Automatic adds a real choice only when there is a specialist and an ordinary generator."""
    visible = set(ids)
    return bool(visible.intersection(_PLAIN) and visible.difference(_PLAIN, _MAGIC, (AUTO,)))


def choose(ids: Iterable[str], prompt: str) -> str:
    """Only use the visible inventory at run time. Prompt rewriting is an explicit choice."""
    ready = [m for m in ids if m not in _MAGIC and m != AUTO]
    if lettering(prompt, include_short=FLUX3_KLEIN_ID not in ready):
        for model in _PLAIN:
            if model in ready:
                return model
    return default_model([m for m in ready if m not in _PLAIN] or ready)
