import asyncio
import json
from typing import Dict, Any, Callable, Optional, List
from datetime import datetime
from loguru import logger

try:
    import redis
    from rq import Queue, Worker, Connection
    from rq.job import Job
    RQ_AVAILABLE = True
except ImportError:
    RQ_AVAILABLE = False
    logger.warning("RQ and Redis not installed. Using in-memory queue fallback.")

from .config import get_config


class TaskQueue:
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        self.config = get_config()
        self._redis_client = None
        self._queues = {}
        self._in_memory_tasks = []
        self._use_rq = False
        
        if RQ_AVAILABLE:
            self._init_redis()
    
    def _init_redis(self):
        try:
            redis_url = getattr(self.config.system, 'redis_url', 'redis://localhost:6379/0')
            self._redis_client = redis.from_url(redis_url)
            self._redis_client.ping()
            
            self._queues = {
                'translation': Queue('translation', connection=self._redis_client),
                'compliance': Queue('compliance', connection=self._redis_client),
                'approval': Queue('approval', connection=self._redis_client),
                'reporting': Queue('reporting', connection=self._redis_client),
                'default': Queue('default', connection=self._redis_client),
                'high_priority': Queue('high_priority', connection=self._redis_client),
            }
            self._use_rq = True
            logger.info("Redis Queue initialized successfully")
        except Exception as e:
            logger.warning(f"Failed to connect to Redis: {e}. Using in-memory queue fallback.")
            self._use_rq = False
    
    def enqueue(
        self,
        task_type: str,
        func: Callable,
        *args,
        queue_name: str = 'default',
        priority: str = 'normal',
        **kwargs
    ) -> str:
        task_id = f"{task_type}_{datetime.now().timestamp()}_{abs(hash(str(args) + str(kwargs)))}"
        
        if self._use_rq:
            queue = self._queues.get(queue_name, self._queues['default'])
            try:
                job = queue.enqueue(
                    func,
                    *args,
                    **kwargs,
                    job_id=task_id,
                    job_timeout='30m',
                    result_ttl=86400,
                )
                logger.info(f"Task {task_id} enqueued to {queue_name} queue")
                return task_id
            except Exception as e:
                logger.error(f"Failed to enqueue task {task_id} to Redis: {e}")
                return self._enqueue_memory(task_id, func, args, kwargs)
        else:
            return self._enqueue_memory(task_id, func, args, kwargs)
    
    def _enqueue_memory(self, task_id: str, func: Callable, args: tuple, kwargs: dict) -> str:
        self._in_memory_tasks.append({
            'task_id': task_id,
            'func': func,
            'args': args,
            'kwargs': kwargs,
            'created_at': datetime.now(),
            'status': 'pending',
        })
        logger.info(f"Task {task_id} enqueued to in-memory queue")
        return task_id
    
    async def process_in_memory_queue(self, max_tasks: int = 100) -> Dict[str, Any]:
        if not self._in_memory_tasks:
            return {'processed': 0, 'failed': 0}
        
        processed = 0
        failed = 0
        
        tasks_to_process = self._in_memory_tasks[:max_tasks]
        self._in_memory_tasks = self._in_memory_tasks[max_tasks:]
        
        for task_info in tasks_to_process:
            try:
                task_info['status'] = 'processing'
                func = task_info['func']
                
                if asyncio.iscoroutinefunction(func):
                    await func(*task_info['args'], **task_info['kwargs'])
                else:
                    loop = asyncio.get_event_loop()
                    await loop.run_in_executor(None, func, *task_info['args'], **task_info['kwargs'])
                
                task_info['status'] = 'completed'
                processed += 1
            except Exception as e:
                logger.error(f"Task {task_info['task_id']} failed: {e}")
                task_info['status'] = 'failed'
                task_info['error'] = str(e)
                failed += 1
        
        return {'processed': processed, 'failed': failed}
    
    def get_job_status(self, job_id: str) -> Optional[str]:
        if self._use_rq:
            try:
                job = Job.fetch(job_id, connection=self._redis_client)
                return job.get_status()
            except Exception:
                return None
        else:
            for task in self._in_memory_tasks:
                if task['task_id'] == job_id:
                    return task['status']
            return None
    
    def get_queue_stats(self) -> Dict[str, Any]:
        if self._use_rq:
            stats = {}
            for name, queue in self._queues.items():
                stats[name] = {
                    'count': queue.count,
                    'job_ids': queue.job_ids,
                }
            return stats
        else:
            return {
                'in_memory': {
                    'count': len(self._in_memory_tasks),
                    'pending': sum(1 for t in self._in_memory_tasks if t['status'] == 'pending'),
                }
            }
    
    def is_available(self) -> bool:
        return self._use_rq


def get_task_queue() -> TaskQueue:
    return TaskQueue()
