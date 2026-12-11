"""
Converts reports/paper/socialguard_ieee_paper.tex into an editable IEEE-formatted
Microsoft Word document (reports/paper/socialguard_ieee_paper.docx).

Edit socialguard_ieee_paper.tex and re-run this script anytime to regenerate the .docx:
    backend\\.venv\\Scripts\\python.exe reports\\paper\\tex_to_docx.py
"""

import re
from pathlib import Path
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

PAPER_DIR = Path(__file__).resolve().parent
TEX_PATH = PAPER_DIR / "socialguard_ieee_paper.tex"
DOCX_PATH = PAPER_DIR / "socialguard_ieee_paper.docx"

ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"]


def clean_latex_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    replacements = {
        r"\%": "%",
        r"\&": "&",
        r"\_": "_",
        r"\\$": "$",
        r"---": "—",
        r"--": "–",
        r"``": "“",
        r"''": "”",
        r"`": "‘",
        r"~": " ",
        r"^{\dagger}": "†",
        r"\ge": "≥",
        r"\le": "≤",
        r"\subseteq": "⊆",
        r"\in": "∈",
        r"\times": "×",
        r"\cdot": "·",
        r"\text{": "",
    }
    for k, v in replacements.items():
        text = text.replace(k, v)
    text = re.sub(r"\\label\{[^}]+\}", "", text)
    text = re.sub(r"\\ref\{[^}]+\}", "IV-C", text)
    text = re.sub(r"\\cite\{([^}]+)\}", lambda m: f"[{m.group(1)}]", text)
    text = re.sub(r"\\textsc\{([^}]+)\}", lambda m: m.group(1).upper(), text)
    text = re.sub(r"\\frac\{([^}]+)\}\{([^}]+)\}", r"(\1) / (\2)", text)
    return text.strip()


def add_formatted_runs(paragraph, text: str, base_size: float = 10.0):
    """Adds runs to a paragraph preserving \\textbf, \\emph, \\texttt, and $math$."""
    pattern = re.compile(r"(\\textbf\{[^}]+\}|\\emph\{[^}]+\}|\\texttt\{[^}]+\}|\$[^$]+\$)")
    pos = 0
    for match in pattern.finditer(text):
        if match.start() > pos:
            r = paragraph.add_run(clean_latex_text(text[pos:match.start()]))
            r.font.name = "Times New Roman"
            r.font.size = Pt(base_size)
        token = match.group(0)
        if token.startswith(r"\textbf{"):
            r = paragraph.add_run(clean_latex_text(token[8:-1]))
            r.bold = True
            r.font.name = "Times New Roman"
            r.font.size = Pt(base_size)
        elif token.startswith(r"\emph{"):
            r = paragraph.add_run(clean_latex_text(token[6:-1]))
            r.italic = True
            r.font.name = "Times New Roman"
            r.font.size = Pt(base_size)
        elif token.startswith(r"\texttt{"):
            r = paragraph.add_run(clean_latex_text(token[8:-1]))
            r.font.name = "Consolas"
            r.font.size = Pt(base_size - 0.5)
        elif token.startswith("$") and token.endswith("$"):
            r = paragraph.add_run(clean_latex_text(token[1:-1]))
            r.italic = True
            r.font.name = "Times New Roman"
            r.font.size = Pt(base_size)
        pos = match.end()
    if pos < len(text):
        r = paragraph.add_run(clean_latex_text(text[pos:]))
        r.font.name = "Times New Roman"
        r.font.size = Pt(base_size)


def set_two_columns(section):
    sectPr = section._sectPr
    cols = sectPr.xpath("./w:cols")
    if cols:
        cols[0].set(qn("w:num"), "2")
        cols[0].set(qn("w:space"), "360")
    else:
        el = OxmlElement("w:cols")
        el.set(qn("w:num"), "2")
        el.set(qn("w:space"), "360")
        sectPr.append(el)


def set_cell_borders(cell, top=False, bottom=False):
    tcPr = cell._tc.get_or_add_tcPr()
    tcBorders = OxmlElement("w:tcBorders")
    for side, enabled in [("top", top), ("bottom", bottom), ("left", False), ("right", False)]:
        b = OxmlElement(f"w:{side}")
        b.set(qn("w:val"), "single" if enabled else "none")
        b.set(qn("w:sz"), "6" if enabled else "0")
        b.set(qn("w:space"), "0")
        b.set(qn("w:color"), "000000")
        tcBorders.append(b)
    tcPr.append(tcBorders)


def extract_block(tex: str, tag: str) -> str:
    m = re.search(rf"\\{tag}\{{(.*?)\}}", tex, re.DOTALL)
    return m.group(1) if m else ""


def extract_env(tex: str, env: str) -> str:
    m = re.search(rf"\\begin\{{{env}\}}(.*?)\\end\{{{env}\}}", tex, re.DOTALL)
    return m.group(1) if m else ""


def parse_table(table_tex: str, doc: Document, table_idx: int):
    cap_m = re.search(r"\\caption\{(.*?)\}", table_tex, re.DOTALL)
    caption = clean_latex_text(cap_m.group(1)) if cap_m else f"Table {table_idx}"
    p_cap = doc.add_paragraph()
    p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_cap.paragraph_format.space_before = Pt(6)
    p_cap.paragraph_format.space_after = Pt(2)
    r_cap = p_cap.add_run(f"TABLE {ROMAN[table_idx - 1]}: {caption.upper()}")
    r_cap.bold = True
    r_cap.font.name = "Times New Roman"
    r_cap.font.size = Pt(8.5)

    tab_m = re.search(r"\\begin\{tabular\}\{[^}]+\}(.*?)\\end\{tabular\}", table_tex, re.DOTALL)
    if not tab_m:
        return
    raw_body = tab_m.group(1)
    raw_body = re.sub(r"\\(toprule|midrule|bottomrule)", "", raw_body)
    raw_body = re.sub(r"\\multicolumn\{[^}]+\}\{[^}]+\}\{(.*?)\}", r"\1", raw_body)
    rows = [r.strip() for r in raw_body.split(r"\\") if r.strip()]
    parsed_rows = [[c.strip() for c in r.split("&")] for r in rows]
    if not parsed_rows:
        return
    num_cols = max(len(r) for r in parsed_rows)
    table = doc.add_table(rows=len(parsed_rows), cols=num_cols)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER

    for r_i, row_vals in enumerate(parsed_rows):
        for c_i in range(num_cols):
            val = row_vals[c_i] if c_i < len(row_vals) else ""
            cell = table.cell(r_i, c_i)
            cell.paragraphs[0].paragraph_format.space_before = Pt(1)
            cell.paragraphs[0].paragraph_format.space_after = Pt(1)
            add_formatted_runs(cell.paragraphs[0], val, base_size=8.5)
            set_cell_borders(
                cell,
                top=(r_i == 0),
                bottom=(r_i == 0 or r_i == len(parsed_rows) - 1),
            )
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def build_docx():
    tex = TEX_PATH.read_text(encoding="utf-8")
    doc = Document()

    # Page margins (IEEE standard-like 0.75 in)
    sec = doc.sections[0]
    sec.top_margin = Inches(0.75)
    sec.bottom_margin = Inches(0.75)
    sec.left_margin = Inches(0.65)
    sec.right_margin = Inches(0.65)

    # Title
    title = clean_latex_text(extract_block(tex, "title"))
    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_title.paragraph_format.space_after = Pt(6)
    r_title = p_title.add_run(title)
    r_title.bold = True
    r_title.font.name = "Times New Roman"
    r_title.font.size = Pt(18)

    # Author
    p_auth = doc.add_paragraph()
    p_auth.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_auth.paragraph_format.space_after = Pt(10)
    r_auth = p_auth.add_run(
        "SocialGuard Research & Engineering Team\n"
        "Department of Computer Science & Engineering, SocialGuard Project\n"
        "research@socialguard.local"
    )
    r_auth.font.name = "Times New Roman"
    r_auth.font.size = Pt(10)

    # Switch to 2-column IEEE body
    body_sec = doc.add_section(0)  # continuous section break
    body_sec.top_margin = Inches(0.75)
    body_sec.bottom_margin = Inches(0.75)
    body_sec.left_margin = Inches(0.65)
    body_sec.right_margin = Inches(0.65)
    set_two_columns(body_sec)

    # Abstract
    abstract_text = extract_env(tex, "abstract")
    p_abs = doc.add_paragraph()
    p_abs.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    p_abs.paragraph_format.space_after = Pt(4)
    r_abs_lbl = p_abs.add_run("Abstract—")
    r_abs_lbl.bold = True
    r_abs_lbl.italic = True
    r_abs_lbl.font.name = "Times New Roman"
    r_abs_lbl.font.size = Pt(9.5)
    add_formatted_runs(p_abs, abstract_text, base_size=9.5)

    # Keywords
    kw_text = extract_env(tex, "IEEEkeywords")
    p_kw = doc.add_paragraph()
    p_kw.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    p_kw.paragraph_format.space_after = Pt(8)
    r_kw_lbl = p_kw.add_run("Index Terms—")
    r_kw_lbl.bold = True
    r_kw_lbl.italic = True
    r_kw_lbl.font.name = "Times New Roman"
    r_kw_lbl.font.size = Pt(9.5)
    add_formatted_runs(p_kw, kw_text, base_size=9.5)

    # Body between \end{IEEEkeywords} and \begin{thebibliography}
    body_m = re.search(r"\\end\{IEEEkeywords\}(.*?)\\begin\{thebibliography\}", tex, re.DOTALL)
    body_tex = body_m.group(1) if body_m else ""

    # Tokenize sections, subsections, tables, equations, lists, paragraphs
    token_re = re.compile(
        r"(\\section\{[^}]+\}|"
        r"\\subsection\{[^}]+\}|"
        r"\\begin\{table\}.*?\\end\{table\}|"
        r"\\begin\{equation\}.*?\\end\{equation\}|"
        r"\\begin\{itemize\}.*?\\end\{itemize\}|"
        r"\\begin\{enumerate\}.*?\\end\{enumerate\})",
        re.DOTALL,
    )

    sec_num = 0
    sub_num = 0
    table_num = 0
    pos = 0

    def emit_paragraphs(chunk: str):
        for para in re.split(r"\n\s*\n", chunk):
            cleaned = re.sub(r"\\label\{[^}]+\}", "", para).strip()
            if not cleaned:
                continue
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.paragraph_format.space_after = Pt(4)
            add_formatted_runs(p, cleaned, base_size=10.0)

    for m in token_re.finditer(body_tex):
        if m.start() > pos:
            emit_paragraphs(body_tex[pos:m.start()])
        tok = m.group(0)
        if tok.startswith(r"\section{"):
            sec_num += 1
            sub_num = 0
            title_txt = clean_latex_text(tok[9:-1]).upper()
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(8)
            p.paragraph_format.space_after = Pt(4)
            r = p.add_run(f"{ROMAN[sec_num - 1]}. {title_txt}")
            r.bold = True
            r.font.name = "Times New Roman"
            r.font.size = Pt(10.5)
        elif tok.startswith(r"\subsection{"):
            sub_num += 1
            sub_txt = clean_latex_text(tok[12:-1])
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(2)
            r = p.add_run(f"{chr(64 + sub_num)}. {sub_txt}")
            r.italic = True
            r.font.name = "Times New Roman"
            r.font.size = Pt(10.0)
        elif tok.startswith(r"\begin{table}"):
            table_num += 1
            parse_table(tok, doc, table_num)
        elif tok.startswith(r"\begin{equation}"):
            eq_txt = tok.replace(r"\begin{equation}", "").replace(r"\end{equation}", "").strip()
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(4)
            r = p.add_run(f"{clean_latex_text(eq_txt)}    (1)")
            r.italic = True
            r.font.name = "Times New Roman"
            r.font.size = Pt(10.0)
        elif tok.startswith(r"\begin{itemize}") or tok.startswith(r"\begin{enumerate}"):
            is_enum = tok.startswith(r"\begin{enumerate}")
            items = re.split(r"\\item\s+", tok)[1:]
            for idx, item in enumerate(items, 1):
                item_clean = re.sub(r"\\end\{(itemize|enumerate)\}", "", item).strip()
                p = doc.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                p.paragraph_format.left_indent = Inches(0.2)
                p.paragraph_format.space_after = Pt(2)
                prefix = f"{idx}. " if is_enum else "• "
                r_pre = p.add_run(prefix)
                r_pre.font.name = "Times New Roman"
                r_pre.font.size = Pt(10.0)
                add_formatted_runs(p, item_clean, base_size=10.0)
        pos = m.end()

    if pos < len(body_tex):
        emit_paragraphs(body_tex[pos:])

    # References
    bib_m = re.search(r"\\begin\{thebibliography\}\{[^}]+\}(.*?)\\end\{thebibliography\}", tex, re.DOTALL)
    if bib_m:
        p_ref = doc.add_paragraph()
        p_ref.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_ref.paragraph_format.space_before = Pt(8)
        p_ref.paragraph_format.space_after = Pt(4)
        r_ref = p_ref.add_run("REFERENCES")
        r_ref.bold = True
        r_ref.font.name = "Times New Roman"
        r_ref.font.size = Pt(10.5)

        bib_items = re.split(r"\\bibitem\{[^}]+\}\s*", bib_m.group(1))[1:]
        for idx, b_item in enumerate(bib_items, 1):
            p_b = doc.add_paragraph()
            p_b.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p_b.paragraph_format.left_indent = Inches(0.2)
            p_b.paragraph_format.first_line_indent = Inches(-0.2)
            p_b.paragraph_format.space_after = Pt(2)
            r_num = p_b.add_run(f"[{idx}] ")
            r_num.font.name = "Times New Roman"
            r_num.font.size = Pt(9.0)
            add_formatted_runs(p_b, b_item.strip(), base_size=9.0)

    doc.save(DOCX_PATH)
    print(f"Generated {DOCX_PATH} ({DOCX_PATH.stat().st_size} bytes)")


if __name__ == "__main__":
    build_docx()
