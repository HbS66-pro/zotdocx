# -*- coding: utf-8 -*-
"""只读访问 zotero.sqlite：查 itemID、key、题名、DOI、年份、作者，供 repair 和 lift 使用。

写库是禁止的——这个工具只在 docx 一侧动手。
"""
import os
import re
import shutil
import sqlite3
import tempfile
import unicodedata

# Zotero itemType → CSL type（其余未列出类型默认按 article-journal 处理）
_CSL_TYPE = {
    'journalArticle': 'article-journal',
    'conferencePaper': 'paper-conference',
    'book': 'book',
    'bookSection': 'chapter',
    'thesis': 'thesis',
    'report': 'report',
    'patent': 'patent',
    'webpage': 'webpage',
    'preprint': 'article',
    'standard': 'standard',
    'magazineArticle': 'article-magazine',
    'newspaperArticle': 'article-newspaper',
    'manuscript': 'manuscript',
    'dataset': 'dataset',
    'computerProgram': 'software',
    'document': 'document',
}
_NON_BIB_TYPES = {'attachment', 'note', 'annotation'}

_DOI_RE = re.compile(r'10\.\d{4,9}/[-._;()/:A-Za-z0-9]+')
_YEAR_RE = re.compile(r'(?<!\d)((?:19|20)\d{2})(?!\d)')
_CJK_RE = re.compile(r'[\u4e00-\u9fff]')


def _norm(text):
    """归一化文本用于稳健比对：NFKC 折半角、小写、去掉所有空白与中英文标点。"""
    if not text:
        return ''
    text = unicodedata.normalize('NFKC', text)
    return re.sub(r'[^0-9a-z\u4e00-\u9fff]+', '', text.lower())


def _extract_dois(text):
    out = []
    for m in _DOI_RE.finditer(text or ''):
        doi = m.group(0).rstrip('.,;)]}>').lower()
        if doi and doi not in out:
            out.append(doi)
    return out


def default_db():
    """按常见位置找一个 zotero.sqlite：先看 ZOTERO_DB，再看数据目录；都没有返回 None。"""
    env = os.environ.get('ZOTERO_DB')
    if env:
        return os.path.expanduser(env)
    home = os.path.expanduser('~')
    for path in (os.path.join(home, 'Zotero', 'zotero.sqlite'),
                 os.path.join(home, '.zotero', 'zotero', 'zotero.sqlite')):
        if os.path.isfile(path):
            return path
    return None


class Library:
    def __init__(self, db_path):
        self.path = os.path.abspath(db_path)
        if not os.path.isfile(self.path):
            raise FileNotFoundError(self.path)
        self.ids = set()
        self.deleted = set()
        self.non_bib_ids = set()
        self.key_to_id = {}
        self.id_to_key = {}
        self.titles = {}
        self.dois = {}
        self.years = {}
        self.item_types = {}
        self.first_authors = {}
        self.item_library = {}
        self.group_by_lib = {}
        self.uri_prefix = 'http://zotero.org/users/0/items/'
        self._doi_index = {}
        self._norm_titles = []
        self._load()

    def _load(self):
        fd, tmp = tempfile.mkstemp(prefix='zotdocx_lib_ro_', suffix='.sqlite')
        os.close(fd)
        shutil.copy2(self.path, tmp)          # 库可能在用，复制一份只读
        con = sqlite3.connect(tmp)
        try:
            self.ids = {r[0] for r in con.execute('select itemID from items')}
            self.key_to_id = {r[1]: r[0] for r in con.execute('select itemID, key from items')}
            self.id_to_key = {v: k for k, v in self.key_to_id.items()}
            try:
                self.item_library = {r[0]: r[1] for r in con.execute('select itemID, libraryID from items')}
                self.group_by_lib = {r[1]: r[0] for r in con.execute('select groupID, libraryID from groups')}
            except sqlite3.Error:
                pass
            try:
                self.deleted = {r[0] for r in con.execute('select itemID from deletedItems')}
            except sqlite3.Error:
                pass
            try:
                for iid, tname in con.execute(
                    'select i.itemID, t.typeName from items i '
                    'join itemTypes t on t.itemTypeID = i.itemTypeID'
                ):
                    if tname in _NON_BIB_TYPES:
                        self.non_bib_ids.add(iid)
                    else:
                        self.item_types[iid] = _CSL_TYPE.get(tname, 'article-journal')
            except sqlite3.Error:
                pass
            self.titles = {r[0]: r[1] for r in con.execute(
                'select i.itemID, v.value from items i '
                'join itemData d on d.itemID = i.itemID '
                'join fields f on f.fieldID = d.fieldID and f.fieldName = "title" '
                'join itemDataValues v on v.valueID = d.valueID')}
            try:
                self.dois = {r[0]: (r[1] or '').strip() for r in con.execute(
                    'select i.itemID, v.value from items i '
                    'join itemData d on d.itemID = i.itemID '
                    'join fields f on f.fieldID = d.fieldID and f.fieldName = "DOI" '
                    'join itemDataValues v on v.valueID = d.valueID') if (r[1] or '').strip()}
            except sqlite3.Error:
                pass
            try:
                for iid, val in con.execute(
                    'select i.itemID, v.value from items i '
                    'join itemData d on d.itemID = i.itemID '
                    'join fields f on f.fieldID = d.fieldID and f.fieldName = "date" '
                    'join itemDataValues v on v.valueID = d.valueID'
                ):
                    m = _YEAR_RE.search(val or '')
                    if m:
                        self.years[iid] = m.group(1)
            except sqlite3.Error:
                pass
            try:
                for iid, last_name in con.execute(
                    'select ic.itemID, c.lastName from itemCreators ic '
                    'join creators c on c.creatorID = ic.creatorID '
                    'order by ic.itemID, ic.orderIndex'
                ):
                    if iid not in self.first_authors and (last_name or '').strip():
                        self.first_authors[iid] = last_name.strip()
            except sqlite3.Error:
                pass
            try:
                acct = {k: v for k, v in con.execute(
                    'select key, value from settings where setting = "account"'
                )}
                uid = str(acct.get('userID') or '').strip()
                lkey = str(acct.get('localUserKey') or '').strip()
                if uid and uid.isdigit() and uid != '0':
                    self.uri_prefix = 'http://zotero.org/users/%s/items/' % uid
                elif lkey:
                    self.uri_prefix = 'http://zotero.org/users/local/%s/items/' % lkey
            except sqlite3.Error:
                pass
        finally:
            con.close()
            try:
                os.remove(tmp)
            except OSError:
                pass
        self._build_indexes()

    def _build_indexes(self):
        valid = self.ids - self.deleted - self.non_bib_ids
        doi_idx = {}
        for iid in valid:
            d = self.dois.get(iid)
            if d:
                for tok in _extract_dois(d) or [d.strip().lower()]:
                    doi_idx.setdefault(tok, []).append(iid)
        self._doi_index = doi_idx

        norm_titles = []
        for iid in valid:
            title = self.titles.get(iid)
            if not title:
                continue
            nt = _norm(title)
            if nt:
                norm_titles.append((iid, nt, bool(_CJK_RE.search(nt))))
        self._norm_titles = norm_titles

    # --- repair 用到的四问 ---
    def has(self, i):
        if i is None:
            return False
        try:
            return int(i) in self.ids
        except (TypeError, ValueError):
            return False

    def id_of_key(self, key):
        return self.key_to_id.get(key)

    def key_of(self, item_id):
        return self.id_to_key.get(item_id)

    def find_by_title(self, title):
        if not title:
            return []
        t = title.strip().lower()
        return [i for i, s in self.titles.items() if (s or '').strip().lower() == t]

    # --- lift 查库造域用 ---
    def uri_of(self, item_id):
        key = self.key_of(item_id)
        if not key:
            return None
        lib_id = self.item_library.get(item_id)
        if lib_id in self.group_by_lib:
            return 'http://zotero.org/groups/%s/items/%s' % (self.group_by_lib[lib_id], key)
        return self.uri_prefix + key

    def csl_item(self, item_id):
        """按 Zotero CSL_CITATION 格式构造单条 citationItem（不含 position）。"""
        uri = self.uri_of(item_id)
        item_data = {
            'id': item_id,
            'type': self.item_types.get(item_id, 'article-journal'),
            'title': self.titles.get(item_id, ''),
        }
        if item_id in self.dois:
            item_data['DOI'] = self.dois[item_id]
        if item_id in self.years:
            item_data['issued'] = {'date-parts': [[int(self.years[item_id])]]}
        return {
            'id': item_id,
            'uris': [uri] if uri else [],
            'itemData': item_data,
        }

    def match_reference(self, raw_text):
        """从一条纯文本参考文献中严格匹配 Zotero 条目。

        返回 (item_id, 依据, 题名) 或 (None, '未匹配'|'多义', 说明)。
        策略：DOI 精确 → 反转归一化题名包含 → 年份/第一作者消歧；宁缺毋滥，不猜。
        """
        if not (raw_text or '').strip():
            return None, '未匹配', '参考文献条目为空'

        # 1) DOI 精确命中
        for doi in _extract_dois(raw_text):
            hits = self._doi_index.get(doi)
            if hits:
                if len(hits) == 1:
                    iid = hits[0]
                    return iid, 'DOI', self.titles.get(iid, '')
                names = ' / '.join((self.titles.get(i, str(i))[:28]) for i in hits[:3])
                return None, '多义', '同一 DOI 命中库中 %d 条：%s' % (len(hits), names)

        # 2) 反转归一化题名包含（不依赖切分参考文献标点格式）
        norm_line = _norm(raw_text)
        years_in_line = set(_YEAR_RE.findall(raw_text))
        cands = []
        for iid, nt, has_cjk in self._norm_titles:
            if nt not in norm_line:
                continue
            min_len = 6 if has_cjk else 12
            if len(nt) < min_len:
                # 极短题名：必须同时命中年份和第一作者才允许进入候选，防止普通词误撞
                y = self.years.get(iid)
                fa = _norm(self.first_authors.get(iid, ''))
                if not (y and y in years_in_line and fa and fa in norm_line):
                    continue
            cands.append((iid, nt))

        if not cands:
            return None, '未匹配', 'Zotero 库中未精确命中（请检查是否已入库或题名是否被 AI 改写）'

        # 若有多个命中，剔除被更长命中题名严格包含的短题名（同题名重复条目保留，判多义）
        if len(cands) > 1:
            kept = []
            for iid, nt in cands:
                if any(nt != other_nt and nt in other_nt for _, other_nt in cands):
                    continue
                kept.append((iid, nt))
            if kept:
                cands = kept

        ids = [iid for iid, _ in cands]
        reason = '题名'

        # 3) 多候选消歧：先年份、再第一作者
        if len(ids) > 1 and years_in_line:
            by_year = [i for i in ids if self.years.get(i) in years_in_line]
            if by_year:
                ids = by_year
                reason = '题名+年份'
        if len(ids) > 1:
            by_author = [i for i in ids
                         if _norm(self.first_authors.get(i, ''))
                         and _norm(self.first_authors.get(i, '')) in norm_line]
            if by_author:
                ids = by_author
                reason += '+作者'

        if len(ids) == 1:
            iid = ids[0]
            return iid, reason, self.titles.get(iid, '')
        names = ' / '.join((self.titles.get(i, str(i))[:28]) for i in ids[:3])
        return None, '多义', '库中匹配到 %d 条：%s' % (len(ids), names)

    # --- status 用的分类 ---
    def classify(self, i):
        if i is None:
            return '缺 id'
        if isinstance(i, int) or (isinstance(i, str) and i.isdigit()):
            n = int(i)
            if n in self.ids:
                return '存在'
            return '回收站' if n in self.deleted else '缺失'
        s = str(i)
        key = s.split('/')[-1]
        return '会话号(可解析)' if key in self.key_to_id else '会话号(库中无)'
