# -*- coding: utf-8 -*-
"""lift 从零查库造域的回归测试（合成 docx + 合成 sqlite，不接触真实论文或真实库）。

覆盖：
  * 全纯文本 AI 稿（0 个既有 Zotero 域）按文末参考文献表 + zotero.sqlite 从零造域；
  * DOI 精确命中、中文/英文归一化题名命中（含 & 特殊字符 XML 转义）、年份消歧；
  * 过滤 PDF 附件（attachment）和回收站条目（deletedItems）；
  * 整句单 <w:r> 内嵌引用拆分、连号 [1-3]、全角逗号 [2，3]、跨相邻 run 碎片 `[`+`1`+`]`；
  * 未入库条目、同名多义条目跳过并报错，日期 [2026-05-17] 与表格/图题/表注不误伤；
  * 新造域默认上标、前后正文保持非上标、可见文字逐字符不变；
  * CLI 干跑 / --apply / --no-lib 与 status 闭环复检。
"""
import hashlib
import io
import os
import sqlite3
import sys
import tempfile
import zipfile
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from lxml import etree                                     # noqa: E402
from make_fixture import CONTENT_TYPES, W                  # noqa: E402
from zotdocx.analyze import Document, BODY, TABLE, NOTE, CAPTION  # noqa: E402
from zotdocx.cli import main as cli_main                   # noqa: E402
from zotdocx.docxfile import DOC, Docx                     # noqa: E402
from zotdocx.library import Library                        # noqa: E402
from zotdocx.lift import lift_xml                          # noqa: E402


def make_db(path):
    con = sqlite3.connect(path)
    con.executescript("""
        create table itemTypes (itemTypeID int primary key, typeName text);
        create table items (itemID int primary key, itemTypeID int, key text);
        create table deletedItems (itemID int primary key);
        create table fields (fieldID int primary key, fieldName text);
        create table itemDataValues (valueID int primary key, value text);
        create table itemData (itemID int, fieldID int, valueID int);
        create table creators (creatorID int primary key, firstName text, lastName text);
        create table itemCreators (itemID int, creatorID int, orderIndex int);
        create table settings (setting text, key text, value text);

        insert into itemTypes values (1, 'journalArticle'), (2, 'attachment'), (3, 'conferencePaper');
        insert into fields values (1, 'title'), (2, 'DOI'), (3, 'date');
        insert into settings values ('account', 'userID', '987654');

        -- 条目 101：英文含 & 符号，测题名匹配与 XML 转义
        insert into items values (101, 1, 'KEY00101');
        insert into itemDataValues values (1, 'Grinding & Separation Dynamics in Synthetic Mills');
        insert into itemDataValues values (2, '2022-05');
        insert into itemData values (101, 1, 1), (101, 3, 2);

        -- 条目 101 的同名附件（必须被过滤，不触发多义）
        insert into items values (199, 2, 'ATT00199');
        insert into itemData values (199, 1, 1);

        -- 条目 102：测 DOI 精确匹配（即使参考文献里题名被 AI 略写）
        insert into items values (102, 3, 'KEY00102');
        insert into itemDataValues values (3, 'Full Official Conference Paper Title That AI Shortened');
        insert into itemDataValues values (4, '10.1016/j.demo.2024.0002');
        insert into itemDataValues values (5, '2024');
        insert into itemData values (102, 1, 3), (102, 2, 4), (102, 3, 5);

        -- 条目 103a / 103b：中文同名不同年份，测年份消歧（应命中 2023 的 103）
        insert into items values (103, 1, 'KEY00103');
        insert into items values (104, 1, 'KEY00104');
        insert into itemDataValues values (6, '合成演示中文论文标题研究');
        insert into itemDataValues values (7, '2023');
        insert into itemDataValues values (8, '2021');
        insert into itemData values (103, 1, 6), (103, 3, 7);
        insert into itemData values (104, 1, 6), (104, 3, 8);

        -- 条目 105：在回收站里（deletedItems），不能命中
        insert into items values (105, 1, 'KEY00105');
        insert into deletedItems values (105);
        insert into itemDataValues values (9, '库里不存在的合成文章');
        insert into itemData values (105, 1, 9);

        -- 条目 106 / 107：完全同名同年份，必须判多义跳过
        insert into items values (106, 1, 'KEY00106');
        insert into items values (107, 1, 'KEY00107');
        insert into itemDataValues values (10, '重复题名合成演示条目');
        insert into itemDataValues values (11, '2024');
        insert into itemData values (106, 1, 10), (106, 3, 11);
        insert into itemData values (107, 1, 10), (107, 3, 11);
    """)
    con.commit()
    con.close()


def make_ai_docx(path):
    """构造一篇 0 个既有 Zotero 域的纯文本 AI 稿（含自闭合标签、dirty 域、致谢等边界）。"""
    body = (
        # 段0：无属性自闭合空段（测 SCAN 与 lxml 段落索引对齐）
        '<w:p/>'
        # 段1：整句单 run 内嵌 [1] 与 [1,2]，且含自闭合空 run
        '<w:p><w:r w:rsidR="00112233"/><w:r><w:rPr><w:sz w:val="24"/></w:rPr>'
        '<w:t>已有研究表明该规律显著[1]，后续实验进一步验证[1,2]。</w:t></w:r></w:p>'
        # 段2：连号区间 [1-3] + 全角逗号 [2，3] + 重复编号 [1,1]
        '<w:p><w:r><w:t>多篇文献[1-3]、对比研究[2，3]与重复引用[1,1]得出一致结论。</w:t></w:r></w:p>'
        # 段3：被 Word 拆碎在连续三个 run 里的 `[` + `1` + `]` + 带 dirty 的普通域（域内 [1] 不能被误改）
        '<w:p><w:r><w:t>碎片测试</w:t></w:r>'
        '<w:r><w:t>[</w:t></w:r><w:r><w:t>1</w:t></w:r><w:r><w:t>]</w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="begin" w:dirty="true"/></w:r>'
        '<w:r><w:instrText> REF _Ref1 </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        '<w:r><w:t>[1]</w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        '<w:r><w:t>完成。</w:t></w:r></w:p>'
        # 段4：未入库 [4]、多义 [5]、访问日期 [2026-05-17]
        '<w:p><w:r><w:t>缺失引用[4]、多义引用[5]以及日期[2026-05-17]均不应误改。</w:t></w:r></w:p>'
        # 表格、表注、图题：绝不上宏
        '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>[1]</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
        '<w:p><w:r><w:t>注：表中 [1] 保持纯文本。</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>图1 合成示意图 [1]</w:t></w:r></w:p>'
        # 文末纯文本参考文献表（含 3.无空格 + 后接致谢编号 1. 不冲突）
        '<w:p><w:r><w:t>参考文献</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>[1] Smith A. Grinding &amp; Separation Dynamics in Synthetic Mills[J]. Demo J, 2022.</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>[2] Doe B. Shortened AI Title. Proc Demo, 2024. DOI: 10.1016/j.demo.2024.0002.</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>3.李明. 合成演示中文论文标题研究[J]. 某期刊, 2023, 10(2): 1-8.</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>[4] 王五. 库里不存在的合成文章[J]. 2025.</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>[5] 重复题名合成演示条目[J]. 2024.</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>致谢</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>1. 感谢实验室提供的测试条件。</w:t></w:r></w:p>'
    )
    xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
           '<w:document xmlns:w="%s"><w:body>%s<w:sectPr/></w:body></w:document>' % (W, body))
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', CONTENT_TYPES)
        z.writestr('word/document.xml', xml)


def digest(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def main():
    d = tempfile.mkdtemp(prefix='zotdocx_lift_lib_')
    db_path = os.path.join(d, 'zotero.sqlite')
    docx_path = os.path.join(d, 'ai_draft.docx')
    make_db(db_path)
    make_ai_docx(docx_path)

    lib = Library(db_path)
    with Docx(docx_path) as z:
        xml0 = z.text(DOC)
    d0 = Document(xml0.encode('utf-8'))
    assert len(d0.items()) == 0, '初始稿应为 0 个 Zotero 域'

    xml1, rep = lift_xml(xml0, lib=lib)
    etree.fromstring(xml1.encode('utf-8'))   # 验证 XML 合法（含 & 转义）
    d1 = Document(xml1.encode('utf-8'))

    print('查库命中：', [(n, i, w) for n, i, w, _ in rep['matched']])
    print('未匹配/多义：', [(n, s) for n, s, _, _ in rep['unmatched']])
    print('上宏：', rep['lifted'])
    print('跳过：', rep['skipped'])

    assert [(n, i, w) for n, i, w, _ in rep['matched']] == [
        (1, 101, '题名'),
        (2, 102, 'DOI'),
        (3, 103, '题名+年份'),
    ], rep['matched']
    assert [(n, s) for n, s, _, _ in rep['unmatched']] == [
        (4, '未匹配'),
        (5, '多义'),
    ], rep['unmatched']

    # 5 处正文引用应成功上宏：[1], [1,2], [1-3], [2，3], 碎片[1]；[1,1] 因重复编号跳过，dirty 域内 [1] 不受影响
    assert len(d1.items()) == 5, f'应造出 5 个域，实际 {len(d1.items())}'
    assert rep['from_lib'] == 5
    assert any(t == '[1,1]' and '重复编号' in w for t, w in rep['skipped']), rep['skipped']

    # 可见文字逐字符不变
    assert d0.para_text == d1.para_text, '上宏改动了可见文字'

    # 校验每个新造域的 ids、uris（带 userID 987654）、position、上标状态
    got_ids = [f.ids for f in d1.items()]
    assert got_ids == [[101], [101, 102], [101, 102, 103], [102, 103], [101]], got_ids
    for f in d1.items():
        assert f.sup_state == 'all', f'新造域未设为上标：{f.display} -> {f.sup_state}'
        for ci in f.data['citationItems']:
            assert ci['uris'][0].startswith('http://zotero.org/users/987654/items/'), ci['uris']

    # 连号 [1-3] 的 position 为 [0, 1, 2]
    rng_field = d1.items()[2]
    assert [c.get('position') for c in rng_field.data['citationItems']] == [0, 1, 2]

    # 确认拆出来的前后正文 run 没有被误设成上标（段1）
    p1 = d1._paras[1]
    ns = {'w': W}
    plain_runs = [r for r in p1.findall('w:r', ns)
                  if r.find('w:t', ns) is not None and r.find('w:t', ns).text in ('已有研究表明该规律显著', '，后续实验进一步验证', '。')]
    assert len(plain_runs) == 3, '段1 正文拆 run 数量不对'
    for r in plain_runs:
        assert r.find('w:rPr/w:vertAlign', ns) is None, '正文文字被误设成了上标'

    # 表格、表注、图题不误伤；[1,1]、[4]、[5] 保持纯文本；日期 [2026-05-17] 不被当引用
    assert [p.text for p in d1.plains if p.ctx == BODY] == ['[1,1]', '[4]', '[5]']
    assert [p.text for p in d1.plains if p.ctx == TABLE] == ['[1]']
    assert [p.text for p in d1.plains if p.ctx == NOTE] == ['[1]']
    assert [p.text for p in d1.plains if p.ctx == CAPTION] == ['[1]']

    # ---- CLI 闭环：--no-lib / 干跑 / --apply / status 复检 ----
    before = digest(docx_path)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cli_main(['lift', docx_path, '--no-lib'])
    assert rc == 0 and '无需改动' in buf.getvalue() and digest(docx_path) == before

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cli_main(['lift', docx_path, '--zotero-db', db_path])
    out = buf.getvalue()
    assert rc == 0 and '查库命中' in out and '干跑' in out and digest(docx_path) == before, out
    assert '合成演示中文论文标题研究' not in out, '默认输出不应泄露条目题名'

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cli_main(['lift', docx_path, '--zotero-db', db_path, '--show-text'])
    out_txt = buf.getvalue()
    assert rc == 0 and '合成演示中文论文标题研究' in out_txt and '库里不存在的合成文章' in out_txt, out_txt

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cli_main(['lift', docx_path, '--zotero-db', db_path, '--apply'])
    out = buf.getvalue()
    assert rc == 0 and 'Refresh' in out and digest(docx_path) != before, out

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cli_main(['status', docx_path, '--zotero-db', db_path])
    out = buf.getvalue()
    assert rc == 0 and '整条上标 5' in out and '断链' not in out, out
    print('CLI 闭环与 status 复检通过')
    print('PASS')


if __name__ == '__main__':
    main()
