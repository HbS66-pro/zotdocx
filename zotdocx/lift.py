# -*- coding: utf-8 -*-
"""lift：把正文里的纯文本引用编号 `[n]` / `[a,b]` / `[a-c]` 补成 Zotero 活域。

两种来源自动配合（不写文献库，也不删文末既有参考文献文本）：
  1. 本文档已有单条目活域：优先直接复用（保留原有域格式）；
  2. 传入 zotero.sqlite（lib）时：对本文没出现过的编号，解析文末参考文献列表
     作为线索，按 DOI / 归一化题名（+年份/作者消歧）严格匹配 Zotero 条目，
     从零构造标准 Zotero 引注域，默认显示为上标。

同时支持：
  * 整句在同一个 <w:r> 里的内嵌引用（拆 run 替换，保留前后正文原有格式）；
  * 被 Word 拆碎在连续多个纯文本 <w:r> 里的引用（如 `[` + `1` + `]`）；
  * 连号 `[1-3]` / `[1–3]` 与全角逗号 `[1，2]`。

口径：只处理正文段落；表格、表注、图题、参考文献表一律不动。
"""
import json
import random
import re
import string
from xml.sax.saxutils import escape as xml_escape

from .analyze import BIBLIO, BIBLIO_HEAD_RE, BODY, Document, NUM_RE, nums_of
from .heal import END, SEP, field_spans, instr_of

RPR = re.compile(r'<w:rPr>.*?</w:rPr>', re.S)
RUN = re.compile(r'<w:r(?: [^>]*)?>.*?</w:r>', re.S)
RUN_OPEN = re.compile(r'<w:r(?: [^>]*)?>')
T = re.compile(r'<w:t(?: [^>]*)?>.*?</w:t>', re.S)
T_PARTS = re.compile(r'(<w:t(?: [^>]*)?>)(.*?)(</w:t>)', re.S)
INSTR = re.compile(r'(<w:instrText[^>]*>)(.*?)(</w:instrText>)', re.S)
CITE = re.compile(r'(CSL_CITATION\s*)(\{.*\})(\s*</w:instrText>|$)', re.S)
TOKEN = re.compile(r'<w:t(?: [^>]*)?>(.*?)</w:t>', re.S)
SCAN = re.compile(
    r'<w:p(?:\s[^>]*)?/>|<w:p(?:\s[^>]*)?>|</w:p>'
    r'|<w:fldChar\b[^>]*w:fldCharType="(?:begin|end)"[^>]*/>'
    r'|<w:r(?:\s[^>]*)?/>|<w:r(?:\s[^>]*)?>|</w:r>', re.S)
BIB_ITEM_RE = re.compile(r'^\s*(?:\[\s*(\d+)\s*\]|(\d+)\s*[.、)\uff09]\s*(?!\d))(.+)$')
BIB_STOP_RE = re.compile(
    r'^\s*(致谢|谢辞|附录|作者简介|基金项目|Acknowledgments?|Acknowledgements?|Appendix\b)', re.I)
_UNSAFE_RUN_RE = re.compile(
    r'<w:(?:fldChar|instrText|drawing|pict|object|tab|br|cr|sym|footnoteReference|endnoteReference)\b')
_SCHEMA = 'https://github.com/citation-style-language/schema/raw/master/csl-citation.json'


def _rand_id(used):
    while True:
        c = ''.join(random.choice(string.ascii_letters + string.digits) for _ in range(8))
        if c not in used:
            used.add(c)
            return c


def _json_of(seg):
    instr = instr_of(seg)
    m = CITE.search(instr.strip())
    return json.loads(m.group(2)) if m else None


def _ensure_sup_rpr(rpr):
    """保留原 run 字体/字号等属性，并确保域显示区设为上标。"""
    sup = '<w:vertAlign w:val="superscript"/>'
    if not rpr:
        return '<w:rPr>' + sup + '</w:rPr>'
    if '<w:vertAlign' in rpr:
        return re.sub(r'<w:vertAlign\b[^>]*/>', sup, rpr, count=1)
    return rpr.replace('</w:rPr>', sup + '</w:rPr>', 1)


def _make_text_run(open_tag, rpr, inner_xml):
    """按原 run 的属性与 rPr 构造一个文字 run（空串不生成）。"""
    if not inner_xml:
        return ''
    need_preserve = inner_xml[0].isspace() or inner_xml[-1].isspace()
    t_open = '<w:t xml:space="preserve">' if need_preserve else '<w:t>'
    return '%s%s%s%s</w:t></w:r>' % (open_tag, rpr or '', t_open, inner_xml)


def _build_field(citation_items, disp, base_rpr, used):
    """从零构造标准 Zotero 引注域 XML（单条目与多条目统一处理，默认上标）。"""
    items_out = []
    for idx, ci in enumerate(citation_items):
        c = json.loads(json.dumps(ci))
        if len(citation_items) > 1:
            c['position'] = idx
        items_out.append(c)
    data = {
        'citationID': _rand_id(used),
        'properties': {
            'plainCitation': disp,
            'formattedCitation': '\\super %s\\nosupersub{}' % disp,
            'noteIndex': 0,
        },
        'citationItems': items_out,
        'schema': _SCHEMA,
    }
    payload = xml_escape(json.dumps(data, ensure_ascii=False, separators=(',', ':')))
    sup_rpr = _ensure_sup_rpr(base_rpr)
    return (
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        '<w:r><w:instrText xml:space="preserve"> ADDIN ZOTERO_ITEM CSL_CITATION %s </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        '<w:r>%s<w:t>%s</w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
    ) % (payload, sup_rpr, xml_escape(disp))


def _display_run(block, token):
    """返回 (run_start, run_end, run_text)；run 内必须恰好一个 w:t。"""
    m = re.search(r'<w:t(?: [^>]*)?>%s</w:t>' % re.escape(token), block)
    if not m:
        return None
    rs = [x.start() for x in re.finditer(r'<w:r(?: [^>]*)?>', block, re.S) if x.start() < m.start()]
    rs = rs[-1] if rs else None
    re_ = block.index('</w:r>', m.end()) + len('</w:r>')
    return rs, re_, block[rs:re_]


def _retarget(block, old_tok, new_tok, rpr):
    """把复制来的块改成目标编号与目标格式（确保上标）。"""
    got = _display_run(block, old_tok)
    if not got:
        raise ValueError('源域里找不到显示文字 %s' % old_tok)
    rs, re_, run = got
    run = re.sub(r'(<w:t[^>]*>)%s(</w:t>)' % re.escape(old_tok),
                 lambda m: m.group(1) + new_tok + m.group(2), run, count=1)
    sup_rpr = _ensure_sup_rpr(rpr)
    if RPR.search(run):
        run = RPR.sub(sup_rpr, run, count=1)
    else:
        run = re.sub(r'(<w:r(?: [^>]*)?>)', r'\1' + sup_rpr, run, count=1)
    return block[:rs] + run + block[re_:]


def _merge_blocks(blocks, newdisp, rpr, used):
    """把多个单条目块合并成一个域：JSON 拼接 + 显示区重建（确保上标）。"""
    first = blocks[0]
    if len(INSTR.findall(first)) != 1:
        raise ValueError('源域含多个 instrText，回落到从零构造')
    data = _json_of(first)
    items = list(data.get('citationItems', []))
    for b in blocks[1:]:
        d = _json_of(b)
        items.extend(d.get('citationItems', []))
    for i, it in enumerate(items):
        it['position'] = i
    data['citationItems'] = items
    data.setdefault('properties', {})
    data['properties']['plainCitation'] = newdisp
    fc = data['properties'].get('formattedCitation')
    if isinstance(fc, str) and fc.startswith('\\super'):
        data['properties']['formattedCitation'] = '\\super %s\\nosupersub{}' % newdisp
    data['citationID'] = _rand_id(used)

    # 显示区：清掉多余 run，只留第一个文字 run 并写入新编号
    s = first.index(SEP) + len(SEP)
    e = first.index(END)
    region = first[s:e]
    runs = RUN.findall(region)
    keep, done = [], False
    sup_rpr = _ensure_sup_rpr(rpr)
    for r in runs:
        txt = ''.join(TOKEN.findall(r))
        if txt.strip() == '':
            keep.append(r)
        elif not done:
            nr = re.sub(r'(<w:t[^>]*>).*?(</w:t>)',
                        lambda m: m.group(1) + newdisp + m.group(2),
                        r, count=1, flags=re.S)
            if RPR.search(nr):
                nr = RPR.sub(sup_rpr, nr, count=1)
            else:
                nr = re.sub(r'(<w:r(?: [^>]*)?>)', r'\1' + sup_rpr, nr, count=1)
            keep.append(nr)
            done = True
        elif txt.strip():
            raise ValueError('源域显示区有多个文字 run，拒绝合并（怕丢文字）')
    if not done:
        raise ValueError('源域显示区里没有文字 run')
    body = first[:s] + ''.join(keep) + first[e:]

    # 换 JSON（XML 转义防特殊字符破坏 docx）
    payload = xml_escape(json.dumps(data, ensure_ascii=False, separators=(',', ':')))
    body = INSTR.sub(lambda m: m.group(1) + ' ADDIN ZOTERO_ITEM CSL_CITATION ' + payload + ' ' + m.group(3), body, count=1)
    return body


def _parse_biblio(doc):
    """解析文档参考文献区的编号条目，返回 ({num: raw_line}, dup_nums, bib_para_count)。"""
    entries, dups, count = {}, set(), 0
    for txt, ctx in zip(doc.para_text, doc.para_ctx):
        if ctx != BIBLIO:
            continue
        t = (txt or '').strip()
        if not t or BIBLIO_HEAD_RE.match(t):
            continue
        if BIB_STOP_RE.match(t):
            break
        count += 1
        m = BIB_ITEM_RE.match(t)
        if not m:
            continue
        num = int(m.group(1) or m.group(2))
        if num <= 0 or num >= 1000:
            continue
        if num in entries or num in dups:
            dups.add(num)
            entries.pop(num, None)
        else:
            entries[num] = t
    return entries, sorted(dups), count


def _parse_simple_run(run_xml):
    """若 run_xml 是安全的单 <w:t> 纯文字 run，返回 (open_tag, rpr, inner_xml)，否则 None。"""
    if _UNSAFE_RUN_RE.search(run_xml):
        return None
    ts = list(T_PARTS.finditer(run_xml))
    if len(ts) != 1:
        return None
    om = RUN_OPEN.match(run_xml)
    if not om:
        return None
    rm = RPR.search(run_xml)
    return om.group(0), (rm.group(0) if rm else ''), ts[0].group(2)


def _valid_nums(num_expr):
    nums = nums_of(num_expr)
    if not nums or any(n <= 0 or n >= 1000 for n in nums):
        return None
    return nums


def lift_xml(xml, lib=None):
    """返回 (新 xml, 报告)。lib 为可选 Library 实例，提供时支持查库从零造域。"""
    doc = Document(xml.encode('utf-8'))
    report = {
        'lifted': [],
        'skipped': [],
        'fields_before': len(doc.fields),
        'matched': [],       # [(num, item_id, method, title)]
        'unmatched': [],     # [(num, status, detail, raw_line)]
        'from_lib': 0,
        'bib_count': 0,
        'bib_dups': [],
    }

    # ---- ① 轨道 A：复用本文档已有单条目活域 ----
    num2id = {}
    doc_dups = set()
    for f in doc.items():
        if len(f.ids) == 1 and len(f.nums) == 1:
            n, iid = f.nums[0], f.ids[0]
            if n in doc_dups:
                continue
            if n in num2id and num2id[n] != iid:
                doc_dups.add(n)
                num2id.pop(n, None)
            else:
                num2id[n] = iid

    used = set(re.findall(r'"citationID":"([^"]*)"', xml))
    src_blocks = {}
    src_csl = {}
    for rs, re_ in field_spans(xml):
        seg = xml[rs:re_]
        instr = instr_of(seg)
        if 'ZOTERO_ITEM' not in instr:
            continue
        try:
            d = _json_of(seg)
        except Exception:
            continue
        if d and len(d.get('citationItems', [])) == 1:
            ci = d['citationItems'][0]
            iid = ci.get('id')
            src_blocks.setdefault(iid, seg)
            src_csl.setdefault(iid, ci)

    # ---- ② 轨道 B：解析文末参考文献表 + 查 Zotero 库 ----
    lib_csl = {}        # num -> citationItem dict
    bib_errors = {}     # num -> (status, detail)
    bib_entries, bib_dups, bib_count = _parse_biblio(doc)
    report['bib_count'] = bib_count
    report['bib_dups'] = bib_dups
    for dnum in bib_dups:
        bib_errors[dnum] = ('编号重复', '文末参考文献中 [%d] 出现多次' % dnum)
        report['unmatched'].append((dnum, '编号重复', '文末参考文献中 [%d] 出现多次' % dnum, ''))

    if lib is not None and bib_entries:
        for num in sorted(bib_entries):
            if num in num2id and num2id[num] in src_blocks:
                continue   # 本文已有单条目活域，直接复用
            raw_line = bib_entries[num]
            iid, method, detail = lib.match_reference(raw_line)
            if iid is not None:
                ci = lib.csl_item(iid)
                if not ci['uris']:
                    bib_errors[num] = ('缺 key', '库中条目 %s 缺少 key' % iid)
                    report['unmatched'].append((num, '缺 key', '库中条目 %s 缺少 key' % iid, raw_line[:60]))
                else:
                    lib_csl[num] = ci
                    report['matched'].append((num, iid, method, detail))
            else:
                bib_errors[num] = (method, detail)
                report['unmatched'].append((num, method, detail, raw_line[:60]))

    def _resolve_block(disp_text, nums, base_rpr):
        """把一个引用表达式（单条/多条/连号）构造成活域 XML；失败返回 (None, 原因)。"""
        # 检查是否所有编号都能从已有单条目活域拿到
        all_from_doc = all(n in num2id and num2id[n] in src_blocks for n in nums)
        if all_from_doc:
            blocks = [src_blocks[num2id[n]] for n in nums]
            try:
                if len(blocks) == 1:
                    # 原单条目源域的显示文字可能与 disp_text 不同（如 [1] vs [ 1 ]），先试原样再兜底从零造
                    blk = _retarget(blocks[0], disp_text, disp_text, base_rpr)
                    blk = re.sub(r'"citationID":"[^"]*"', '"citationID":"%s"' % _rand_id(used), blk, count=1)
                    return blk, None
                blk = _merge_blocks(blocks, disp_text, base_rpr, used)
                return blk, None
            except ValueError:
                pass   # 回落到从零构造（用已有单条目域的 citationItem JSON）

        csl_items = []
        used_lib = False
        for n in nums:
            if n in num2id and num2id[n] in src_csl:
                csl_items.append(src_csl[num2id[n]])
            elif n in lib_csl:
                csl_items.append(lib_csl[n])
                used_lib = True
            elif n in bib_errors:
                st, det = bib_errors[n]
                return None, '[%d] %s：%s' % (n, st, det)
            elif lib is None:
                return None, '编号在文档里找不到对应单条目域（未连接 Zotero 库）'
            else:
                return None, '编号 [%d] 在本文活域和文末参考文献表中均未找到' % n

        blk = _build_field(csl_items, disp_text, base_rpr, used)
        if used_lib:
            report['from_lib'] += 1
        return blk, None

    # ---- ③ 扫描正文段落、域外的所有简单文字 run，按连续相邻组处理 ----
    groups = []     # 每项为 [(start, end, p_idx, open_tag, rpr, inner), ...]
    cur_group = []
    p_idx, depth = -1, 0
    run_start = None
    last_end = -1

    def _flush():
        nonlocal cur_group
        if cur_group:
            groups.append(cur_group)
            cur_group = []

    for m in SCAN.finditer(xml):
        tok = m.group(0)
        if tok.startswith('<w:p'):
            _flush()
            p_idx += 1
        elif tok == '</w:p>':
            _flush()
        elif tok.startswith('<w:fldChar'):
            _flush()
            depth += 1 if 'fldCharType="begin"' in tok else -1
        elif tok.startswith('<w:r'):
            if tok.endswith('/>'):
                _flush()
                run_start = None
            elif depth == 0:
                run_start = m.start()
        elif tok == '</w:r>':
            if depth == 0 and run_start is not None:
                if 0 <= p_idx < len(doc.para_ctx) and doc.para_ctx[p_idx] == BODY:
                    parsed = _parse_simple_run(xml[run_start:m.end()])
                    if parsed is not None:
                        if cur_group and run_start != last_end:
                            _flush()
                        cur_group.append((run_start, m.end(), p_idx, parsed[0], parsed[1], parsed[2]))
                        last_end = m.end()
                    else:
                        _flush()
                else:
                    _flush()
            run_start = None
    _flush()

    # ---- ④ 对每个相邻简单 run 组识别引用（支持单 run 内嵌 + 跨相邻 run 碎片）----
    edits = []   # (start, end, replacement_xml)
    for grp in groups:
        # 拼接整组文本并记录每个字符归属的 run 索引与偏移
        joined_parts = []
        spans_meta = []   # (char_start, char_end, run_idx)
        pos = 0
        for idx, item in enumerate(grp):
            txt = item[5]
            joined_parts.append(txt)
            spans_meta.append((pos, pos + len(txt), idx))
            pos += len(txt)
        joined = ''.join(joined_parts)
        matches = list(NUM_RE.finditer(joined))
        if not matches:
            continue

        # 按匹配把整组重建为「原样文字 run + 新造活域」序列
        p_id = grp[0][2]
        out_chunks = []
        cursor = 0
        any_changed = False

        def _emit_plain(c0, c1):
            """按原 run 边界原样输出 [c0, c1) 区间文字，保留各自原有的格式。"""
            if c0 >= c1:
                return
            for s0, s1, ridx in spans_meta:
                a, b = max(c0, s0), min(c1, s1)
                if a < b:
                    _, _, _, otag, rpr, inner = grp[ridx]
                    out_chunks.append(_make_text_run(otag, rpr, inner[a - s0:b - s0]))

        def _rpr_of(c0, c1):
            """取引用数字所在 run 的 rPr（避免取到外层普通 run 而丢上标/字体）。"""
            mid = (c0 + c1) // 2
            for s0, s1, ridx in spans_meta:
                if s0 <= mid < s1:
                    return grp[ridx][4]
            return grp[0][4]

        for mm in matches:
            ms, me = mm.start(), mm.end()
            disp = mm.group(0)
            nums = _valid_nums(mm.group(1))
            if not nums:
                continue
            if len(nums) != len(set(nums)):
                report['skipped'].append((disp, '引用括号内含重复编号'))
                continue
            blk, err = _resolve_block(disp, nums, _rpr_of(ms, me))
            if blk is None:
                report['skipped'].append((disp, err))
                continue
            _emit_plain(cursor, ms)
            out_chunks.append(blk)
            cursor = me
            any_changed = True
            report['lifted'].append((disp, p_id))

        if any_changed:
            _emit_plain(cursor, len(joined))
            edits.append((grp[0][0], grp[-1][1], ''.join(out_chunks)))

    # 从后往前替换，避免字符位移
    for rs, re_, rep_xml in reversed(edits):
        xml = xml[:rs] + rep_xml + xml[re_:]

    report['fields_after'] = len(field_spans(xml))
    after = Document(xml.encode('utf-8'))
    report['left'] = [p.text for p in after.plains if p.ctx == BODY]
    return xml, report
