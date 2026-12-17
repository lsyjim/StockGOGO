"""背景工作管理：分析、回測、AI 判讀、資料更新一律在背景執行緒跑，前端輪詢進度。"""

import itertools
import threading
import time
import traceback


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, job_id, kind, label):
        self.id = job_id
        self.kind = kind
        self.label = label
        self.status = 'running'       # running | done | error | cancelled
        self.progress = None          # 0..1 或 None（不確定）
        self.message = ''
        self.result = None
        self.error = None
        self.started = time.time()
        self.finished = None
        self._cancel = threading.Event()
        self.on_cancel = None         # 例如 AI CancelToken.cancel

    # 給工作函式使用
    def update(self, message=None, progress=None):
        if message is not None:
            self.message = message
        if progress is not None:
            self.progress = max(0.0, min(1.0, float(progress)))

    @property
    def cancelled(self):
        return self._cancel.is_set()

    def check(self):
        if self._cancel.is_set():
            raise Cancelled()

    def snapshot(self):
        return {
            'id': self.id, 'kind': self.kind, 'label': self.label, 'status': self.status,
            'progress': self.progress, 'message': self.message,
            'elapsed': round((self.finished or time.time()) - self.started, 1),
            'result': self.result if self.status == 'done' else None,
            'error': self.error,
        }


class JobManager:
    KEEP_SEC = 600

    def __init__(self):
        self._jobs = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def start(self, kind, fn, *args, label='', exclusive_key=None, **kwargs):
        """fn(job, *args, **kwargs) → result（需可 JSON 序列化）。

        exclusive_key：同 key 已有執行中的工作時不重複啟動，直接回傳那個 job id。
        """
        with self._lock:
            self._gc()
            if exclusive_key:
                for j in self._jobs.values():
                    if j.status == 'running' and getattr(j, 'exclusive_key', None) == exclusive_key:
                        return j.id
            job = Job(f"{kind}-{next(self._ids)}", kind, label)
            job.exclusive_key = exclusive_key
            self._jobs[job.id] = job

        def _run():
            try:
                job.result = fn(job, *args, **kwargs)
                job.status = 'cancelled' if job.cancelled else 'done'
            except Cancelled:
                job.status = 'cancelled'
            except Exception as e:
                job.status = 'error'
                job.error = _friendly(e)
                print(f"[WebUI] 工作 {job.id} 失敗：{e}")
                traceback.print_exc()
            finally:
                job.finished = time.time()
                if job.progress is not None and job.status == 'done':
                    job.progress = 1.0

        threading.Thread(target=_run, name=job.id, daemon=True).start()
        return job.id

    def get(self, job_id):
        job = self._jobs.get(job_id)
        return job.snapshot() if job else None

    def cancel(self, job_id):
        job = self._jobs.get(job_id)
        if not job or job.status != 'running':
            return False
        job._cancel.set()
        if job.on_cancel:
            try:
                job.on_cancel()
            except Exception:
                pass
        job.message = '取消中…'
        return True

    def running(self):
        return [j.snapshot() for j in self._jobs.values() if j.status == 'running']

    def _gc(self):
        now = time.time()
        for k in [k for k, j in self._jobs.items()
                  if j.finished and now - j.finished > self.KEEP_SEC]:
            self._jobs.pop(k, None)


def _friendly(e):
    from webui.db_safe import DbBusyError
    if isinstance(e, DbBusyError):
        return str(e)
    msg = str(e) or e.__class__.__name__
    return msg[:600]
