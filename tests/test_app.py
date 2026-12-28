import json
import sqlite3
import time

import pytest

from superrag import config, llama, models, paths
from superrag.engine import check, mixed_or, source_files

from conftest import make_gguf


def wait(client, n):
    for _ in range(200):
        d = client.get("/api/documents").json()
        if len(d) >= n and all(x["status"] in ("ready", "error") for x in d):
            return d
        time.sleep(0.05)
    raise AssertionError(d)


def ask(client, q, **kw):
    r = client.post("/api/ask", json={"question": q, **kw})
    return [json.loads(x) for x in r.text.splitlines()]


@pytest.fixture(scope="module")
def docs(client):
    files = [("files", ("pump.txt", b"The HX-200 pump needs ISO VG 68 oil every 500 hours.", "text/plain")),
             ("files", ("rules.txt", b"Visitors sign in at the front desk and wear a badge.", "text/plain")),
             ("files", ("sales.csv", b"region,amount\nNorth,100\nSouth,250\nNorth,50\n", "text/csv")),
             ("files", ("bad.pdf", b"garbage", "application/pdf")), ("files", ("tool.exe", b"MZ", "x"))]
    r = client.post("/api/documents", files=files, data={"collection": 0}).json()["results"]
    assert [x["ok"] for x in r] == [True] * 4 + [False]
    return {d["name"]: d for d in wait(client, 4)}


def test_indexing(client, docs):
    assert docs["pump.txt"]["status"] == "ready" and docs["bad.pdf"]["status"] == "error" and docs["bad.pdf"]["error"]
    again = client.post("/api/documents", files=[("files", ("copy.txt", b"The HX-200 pump needs ISO VG 68 oil every 500 hours.", "t"))], data={"collection": 0}).json()
    assert again["results"][0]["duplicate"]


def test_answer_with_source(client, docs):
    llama.Models.reply = "It needs ISO VG 68 oil [1][9]."
    ev = ask(client, "Which oil does the HX-200 pump need?")
    done = ev[-1]
    assert done["type"] == "done" and done["found"] and done["text"] == "It needs ISO VG 68 oil [1]."
    assert done["sources"][0]["doc"] == "pump.txt" and done["used"] == [1] and not done["warnings"]
    assert "".join(e["text"] for e in ev if e["type"] == "text").startswith("It needs")
    chat = client.get(f"/api/chats/{ev[0]['id']}").json()
    assert [m["role"] for m in chat] == ["user", "assistant"]
    assert [f["name"] for f in done["files"]] == ["pump.txt"] and done["files"][0]["cited"] and chat[1]["files"] == done["files"]
    assert client.post(f"/api/messages/{done['id']}/feedback", json={"value": 1}).json()["example"]
    assert client.get("/api/pairs").json()["items"][0]["answer"] == "It needs ISO VG 68 oil."


def test_closed_tab_does_not_block_the_next_question(client, docs):
    import threading

    import httpx
    import uvicorn

    from superrag import server
    llama.Models.reply = "word " * 40000 + "[1]"
    web = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=0, log_level="error", lifespan="off"))
    threading.Thread(target=web.run, daemon=True).start()
    while not web.started:
        time.sleep(0.02)
    url = f"http://127.0.0.1:{web.servers[0].sockets[0].getsockname()[1]}/api/ask"
    with httpx.stream("POST", url, json={"question": "Which oil does the HX-200 pump need?"}, trust_env=False) as r:
        for line in r.iter_lines():
            if '"text": "word' in line:
                break
        assert server.E.busy.locked()
    for _ in range(60):
        if not server.E.busy.locked():
            break
        time.sleep(0.05)
    assert not server.E.busy.locked()
    web.should_exit = True


def test_refuses_what_the_documents_do_not_say(client, docs):
    llama.Models.reply = "Paris."
    done = ask(client, "Who painted the Mona Lisa?")[-1]
    assert not done["found"] and "do not contain" in done["text"] and done["files"] == []
    llama.Models.reply = "NOT_FOUND"
    ev = ask(client, "Which oil colour does the HX-200 pump have?")
    assert not ev[-1]["found"] and not any("NOT_FOUND" in e.get("text", "") for e in ev)


def test_source_files_lists_each_file_once():
    s = [{"n": n, "doc": d, "doc_id": i, "page": p, "place": f"page {p}"} for n, d, i, p in [(1, "a.pdf", 1, 3), (2, "b.pdf", 2, 1), (3, "a.pdf", 1, 7), (4, "c.pdf", 3, 1)]]
    files = source_files("One [3]. Two [2][1]. Three [3].", s)
    assert [(f["name"], f["page"], f["places"]) for f in files] == [("a.pdf", 7, ["page 7", "page 3"]), ("b.pdf", 1, ["page 1"])]
    files = source_files("No citation.", s)
    assert len(files) == 3 and not any(f["cited"] for f in files)
    assert source_files("Not found.", []) == []


def test_calculates_over_a_spreadsheet(client, docs):
    t = f"t{docs['sales.csv']['id']}_1"
    llama.Models.sql = f'SELECT region, SUM(amount) AS total FROM "{t}" GROUP BY region'
    llama.Models.reply = "North sold 150 [1]."
    done = ask(client, "What is the total amount per region?")[-1]
    llama.Models.sql = ""
    assert done["sources"][0]["kind"] == "calculated" and "North | 150" in done["sources"][0]["text"] and not done["warnings"]


@pytest.mark.parametrize("sql", ["DROP TABLE {t}", "DELETE FROM {t}", "SELECT * FROM sqlite_master", "ATTACH 'x.db' AS x", "PRAGMA table_info({t})", "INSERT INTO {t} VALUES(1,2)", "SELECT load_extension('x')"])
def test_queries_are_read_only(client, docs, sql):
    from superrag import server
    t = f"t{docs['sales.csv']['id']}_1"
    with pytest.raises(sqlite3.Error):
        server.E.store.query_tables(sql.format(t=t), {t})
    assert server.E.store.query_tables(f"SELECT COUNT(*) FROM {t}", {t})[1] == [(3,)]


def test_unclear_conditions_are_sent_back():
    assert mixed_or("SELECT SUM(a) FROM t WHERE r='N' AND d LIKE '1%' OR d LIKE '2%'")
    assert mixed_or("SELECT * FROM (SELECT * FROM t WHERE a=1 OR b=2 AND c=3)")
    assert not mixed_or("SELECT SUM(a) FROM t WHERE r='x AND y' AND (d LIKE '1%' OR d LIKE '2%')")
    assert not mixed_or("SELECT a FROM t WHERE d BETWEEN '1' AND '2' OR d IN ('5')")


def test_endless_query_is_stopped(client, docs):
    from superrag import server
    t0 = time.time()
    with pytest.raises(sqlite3.Error):
        server.E.store.query_tables("WITH RECURSIVE a(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM a) SELECT SUM(x) FROM a", set(), seconds=0.5)
    assert time.time() - t0 < 3


def test_disabled_and_deleted_documents_are_not_used(client, docs):
    llama.Models.reply = "Badge [1]."
    i = docs["rules.txt"]["id"]
    client.patch(f"/api/documents/{i}", json={"enabled": False})
    assert not ask(client, "Where do visitors sign in for a badge?")[-1]["found"]
    client.patch(f"/api/documents/{i}", json={"enabled": True})
    assert ask(client, "Where do visitors sign in for a badge?")[-1]["found"]
    client.post("/api/documents/delete", json={"ids": [i]})
    assert not ask(client, "Where do visitors sign in for a badge?")[-1]["found"]


def test_other_web_sites_are_blocked(client):
    assert client.get("/api/status", headers={"host": "evil.example"}).status_code == 403
    assert client.post("/api/settings", json={}, headers={"origin": "http://evil.example"}).status_code == 403


def test_settings_are_checked_and_reset(client):
    get = lambda k: next(s for s in client.get("/api/settings").json()["settings"] if s["key"] == k)
    assert client.post("/api/settings", json={"search.final_k": 5000}).status_code == 400
    assert client.post("/api/settings", json={"models.llm": "missing.gguf"}).status_code == 400
    client.post("/api/settings", json={"search.final_k": 7})
    assert get("search.final_k")["value"] == 7 and get("search.final_k")["changed"]
    config.reload()
    assert get("search.final_k")["value"] == 7
    client.post("/api/settings", json={"search.final_k": None})
    assert not get("search.final_k")["changed"]


def test_new_search_model_updates_all_vectors(client, docs):
    from superrag import server
    make_gguf(paths.MODELS / "embedding" / "Qwen3-Embedding-other.gguf", arch="qwen3", size_mb=60)
    client.post("/api/settings", json={"models.embedding": "Qwen3-Embedding-other.gguf"})
    for _ in range(200):
        if not server.E.store.one("SELECT 1 FROM chunks WHERE sig<>'Qwen3-Embedding-other.gguf'"):
            break
        time.sleep(0.05)
    else:
        raise AssertionError("not updated")
    client.post("/api/settings", json={"models.embedding": None})


def hw(vram, ram=16000):
    g = {"name": "GPU", "vram_mb": vram, "used_mb": 0} if vram else None
    return {"vram_mb": vram, "ram_mb": ram, "gpu": g, "gpus": [g] if g else [], "cores": 8}


@pytest.fixture
def shelf(tmp_path, monkeypatch):
    """The real file sizes of the suggested models."""
    monkeypatch.setattr(paths, "MODELS", tmp_path / "models")
    monkeypatch.setattr(paths, "RUNTIME", tmp_path / "runtime")
    for b in ("cpu", "cuda"):
        (tmp_path / "runtime" / b).mkdir(parents=True)
        (tmp_path / "runtime" / b / "llama-server").touch()
    for f, mb in {"Qwen3.5-4B-UD-Q6_K_XL.gguf": 3954, "Qwen3.5-9B-UD-Q5_K_XL.gguf": 6431, "Qwen3.8-27B-UD-Q4_K_S.gguf": 14650}.items():
        make_gguf(tmp_path / "models" / "llm" / f, size_mb=mb)
    make_gguf(tmp_path / "models" / "embedding" / "Qwen3-Embedding-0.6B-Q8_0.gguf", arch="qwen3", size_mb=610)
    make_gguf(tmp_path / "models" / "reranker" / "Qwen3-Reranker-0.6B-Q8_0.gguf", arch="qwen3", size_mb=610)


@pytest.mark.parametrize("vram,model", [(12288, "Qwen3.5-9B-UD-Q5_K_XL.gguf"), (6144, "Qwen3.5-4B-UD-Q6_K_XL.gguf"), (24576, "Qwen3.8-27B-UD-Q4_K_S.gguf"), (0, "Qwen3.5-4B-UD-Q6_K_XL.gguf")])
def test_picks_the_model_that_fits(shelf, vram, model):
    p = models.auto_plan(hw(vram))
    assert p["llm"] == model and p["backend"] == ("cuda" if vram else "cpu")
    if vram:
        assert p["estimate_mb"] <= vram - 1000


def test_bigger_cards_get_bigger_settings(shelf):
    small, big = (models.auto_plan(hw(v))["settings"] for v in (12288, 24576))
    assert big["search.rerank_k"] > small["search.rerank_k"] and big["index.embed_batch"] >= small["index.embed_batch"]


def test_suggestions_fit_their_cards():
    for t in models.catalog()["tiers"]:
        size = sum(t[k]["size_gb"] for k in ("llm", "embedding", "reranker"))
        assert not t["vram_gb"] or size + 2.2 <= t["vram_gb"] * 1.074, t["vram_gb"]


def test_check_marks_unknown_numbers():
    src = [{"text": "Price: 1,250.00 and 3.456", "doc": "a", "place": "", "context": ""}]
    assert check("It costs 1250 [1], about 3.46.", src, "")[1] == []
    assert "999" in check("It costs 999 [1].", src, "")[1][0]
    assert "does not cite" in check("It costs 1250.", src, "")[1][0]


def test_training_split_keeps_passages_apart(client):
    from superrag import server
    from superrag.finetune import data
    st = server.E.store
    client.post("/api/pairs/delete", json={"everything": True})
    lines = "".join(json.dumps({"question": f"Question {i}?", "answer": f"Answer {i}", "passage": f"Passage {i // 2}"}) + "\n" for i in range(80))
    r = client.post("/api/pairs/import", files={"file": ("x.jsonl", lines + '{"question": "only"}\n')}).json()
    assert r == {"added": 80, "skipped": 1}
    train, test = data.load(st)
    assert len(train) + len(test) == 80 and len(test) >= 5
    assert not {x["passage"] for x in train} & {x["passage"] for x in test}
    import random
    m = data.messages(train[0], train, random.Random(1))
    n = int(m[2]["content"].split("[")[-1].rstrip("]"))
    assert train[0]["passage"] in m[1]["content"].split(f"[{n}]")[1]
