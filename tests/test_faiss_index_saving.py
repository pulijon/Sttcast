"""Guardado del índice FAISS en el servidor de contexto.

Ejecutar con: python tests/test_faiss_index_saving.py
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import faiss
import numpy as np
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "db"))
sys.path.insert(0, str(ROOT))

import context_server  # noqa: E402

DIM = 8
REAL_WRITE = faiss.write_index


def make_index(n):
    index = faiss.IndexIDMap2(faiss.IndexFlatL2(DIM))
    index.add_with_ids(np.eye(DIM, dtype="float32")[:n], np.arange(1000, 1000 + n, dtype="int64"))
    return index


class RagResponse:
    status_code = 200

    def __init__(self, n):
        self.n = n

    def json(self):
        return {"embeddings": [[1.0] * DIM] * self.n, "prompt_tokens": 1, "total_tokens": 1}


class IndexSavingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.index_file = os.path.join(tmp.name, "index.faiss")
        env = {
            "STTCAST_DB_FILE": os.path.join(tmp.name, "test.db"),
            "STTCAST_FAISS_FILE": self.index_file,
            "CONTEXT_SERVER_API_KEY": "test",
            "RAG_SERVER_API_KEY": "test",
            "RAG_SERVER_HOST": "localhost",
            "RAG_SERVER_PORT": "1",
            "OPENAI_API_KEY": "test",
        }
        for patch in (
            mock.patch.dict(os.environ, env),
            mock.patch.object(context_server, "load_env_vars_from_directory"),
            mock.patch.object(context_server, "logcfg"),
            mock.patch.object(context_server, "validate_hmac_auth", return_value="test"),
            mock.patch.object(context_server.requests, "post", return_value=RagResponse(2)),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def total_on_disk(self):
        return faiss.read_index(self.index_file).ntotal

    def add_episode(self, client):
        return client.post("/addsegments", json={
            "epname": "ep1", "epdate": "2026-01-01", "epfile": "ep1.mp3",
            "segments": [{"tag": "Ana", "start": i, "end": i + 1, "content": f"texto {i}"}
                         for i in range(2)],
        })

    def test_replaced_file_survives_shutdown(self):
        REAL_WRITE(make_index(2), self.index_file)
        with TestClient(context_server.app):
            REAL_WRITE(make_index(5), self.index_file)
        self.assertEqual(self.total_on_disk(), 5)

    def test_added_episode_is_saved_once(self):
        REAL_WRITE(make_index(2), self.index_file)
        with mock.patch.object(context_server.faiss, "write_index", side_effect=REAL_WRITE) as write:
            with TestClient(context_server.app) as client:
                self.assertEqual(self.add_episode(client).status_code, 200)
                self.assertEqual(self.total_on_disk(), 4)
            self.assertEqual(write.call_count, 1)
        self.assertEqual(self.total_on_disk(), 4)

    def test_first_episode_creates_the_file(self):
        with TestClient(context_server.app) as client:
            self.assertEqual(self.add_episode(client).status_code, 200)
        self.assertEqual(self.total_on_disk(), 2)

    def test_failed_save_is_retried_on_shutdown(self):
        REAL_WRITE(make_index(2), self.index_file)
        with mock.patch.object(context_server.faiss, "write_index",
                               side_effect=[RuntimeError("disco lleno"), None]) as write:
            with TestClient(context_server.app, raise_server_exceptions=False) as client:
                self.assertEqual(self.add_episode(client).status_code, 500)
            self.assertEqual(write.call_count, 2)
            self.assertEqual(write.call_args.args[0].ntotal, 4)


if __name__ == "__main__":
    unittest.main()
