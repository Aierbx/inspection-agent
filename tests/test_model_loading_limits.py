from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import time


class ModelLoadingTests(TestCase):
    def test_cpu_rerank_forwards_do_not_overlap(self):
        from app.rag import rerank
        from threading import Lock
        start=Barrier(4);lock=Lock();active=0;peak=0
        def predict(pairs):
            nonlocal active,peak
            with lock:
                active+=1;peak=max(peak,active)
            time.sleep(.02)
            with lock: active-=1
            return [0 for _ in pairs]
        def rank():
            start.wait()
            return rerank.rerank_chunks('query',[{'text':'chunk'}],model_name='fake',cache_dir='/tmp')
        with patch.object(rerank,'_load_model',return_value=SimpleNamespace(predict=predict)):
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(lambda _:rank(),range(4)))
        self.assertEqual(peak,1)

    def test_concurrent_embedding_cold_start_loads_one_model(self):
        from app.rag import ingest
        start=Barrier(8)
        def construct(*args,**kwargs):
            time.sleep(.03)
            return SimpleNamespace()
        def load():
            start.wait()
            return ingest.get_embedding_model()
        with patch.object(ingest,'embedding_model',None),patch.object(ingest,'SentenceTransformer',side_effect=construct) as factory:
            with ThreadPoolExecutor(max_workers=8) as pool:
                models=list(pool.map(lambda _:load(),range(8)))
            self.assertEqual(factory.call_count,1)
            self.assertTrue(all(model is models[0] for model in models))
