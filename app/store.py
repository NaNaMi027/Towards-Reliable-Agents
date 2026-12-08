# 本地资料管理：每份文档用独立目录保存原件和 index.json；锁用于协调同一进程内的并发访问。
import json
import threading
import uuid
from pathlib import Path
from .parsing import parse


# 封装原件、索引及文件读写操作。
class Store:
    # 创建数据目录和进程内重入锁。
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    # 遍历资料目录读取索引，返回文档列表。
    def documents(self):
        with self.lock:
            return [json.loads(p.read_text(encoding='utf-8')) for p in sorted(self.root.glob('*/index.json'))]

    # 限制 ID 格式后读取对应索引，不接受任意文件路径。
    def get(self, doc_id):
        if not doc_id.isalnum():
            raise KeyError(doc_id)
        with self.lock:
            p = self.root / doc_id / 'index.json'
            if not p.exists():
                raise KeyError(doc_id)
            return json.loads(p.read_text(encoding='utf-8'))

    def for_question(self, doc_id):
        with self.lock:
            doc = self.get(doc_id)
            if doc.get('parser_version') == 'generic-v3-table-context':
                return self.reindex(doc_id)
            return doc

    # 将保留的原件作为下载响应，文件路径由存储层确定。
    def source(self, doc_id):
        doc = self.get(doc_id)
        return self.root / doc_id / ('source' + Path(doc['name']).suffix.lower())

    # 清理上传名称，保存原件并生成索引；失败时清理此次创建的不完整资料。
    def ingest(self, data, name):
        name = Path(name.replace('\\', '/')).name
        doc_id = uuid.uuid4().hex
        folder = self.root / doc_id
        folder.mkdir()
        path = folder / ('source' + Path(name).suffix.lower())
        try:
            path.write_bytes(data)
            with self.lock:
                doc = parse(path, name, doc_id)
                (folder / 'index.json').write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')
            return doc
        except Exception:
            path.unlink(missing_ok=True)
            folder.rmdir()
            raise

    # 删除指定资料的原件、索引及空目录。
    def delete(self, doc_id):
        with self.lock:
            source = self.source(doc_id)
            source.unlink()
            (source.parent / 'index.json').unlink()
            source.parent.rmdir()

    # 从保留的原件重新解析，以临时文件替换索引；保留文档 ID。
    def reindex(self, doc_id):
        """Reparse the preserved original and atomically replace only its index."""
        with self.lock:
            old = self.get(doc_id)
            path = self.source(doc_id)
            result = parse(path, old['name'], doc_id)
            temp = path.parent / 'index.tmp'
            try:
                temp.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
                # 使用同目录替换减少写入中断导致索引只写一半的风险。
                temp.replace(path.parent / 'index.json')
            finally:
                temp.unlink(missing_ok=True)
            return result
