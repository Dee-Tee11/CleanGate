"""Run the agent over a question set and save one JSON line per question (answer + full trace) in runs/.

Usage:  uv run --env-file .env testset/run.py [--perguntas testset/perguntas_v0.csv] [--out runs/<file>.jsonl] [--ids Q001,Q002]
Resume: re-run with the same --out; questions already answered without error are skipped.
Each line carries the run context (model, git commit, SHA-256 of the question set) so a result can be traced
back to the exact system and data that produced it. With LANGSMITH_TRACING=true, each question is also a
LangSmith run named after its id and tagged with the output file name.
"""
import argparse
import csv
import datetime
import hashlib
import json
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "agent"))
import agent  # noqa: E402  (system under test)


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def trace(messages):
    """Messages as plain dicts: what the model reasoned, which tools it called, what the tools returned."""
    steps = []
    for m in messages:
        step = {"tipo": m.type, "texto": m.text}
        if reasoning := m.additional_kwargs.get("reasoning_content"):
            step["raciocinio"] = reasoning
        if original := m.additional_kwargs.get("texto_modelo"):  # answer before agent.py fixed or flagged it
            step["texto_modelo"] = original
        if calls := getattr(m, "tool_calls", None):
            step["chamadas"] = [{"nome": c["name"], "args": c["args"]} for c in calls]
        if m.type == "tool":
            step["ferramenta"] = m.name
        if usage := getattr(m, "usage_metadata", None):
            step["tokens"] = {"entrada": usage["input_tokens"], "saida": usage["output_tokens"],
                              "cache": usage.get("input_token_details", {}).get("cache_read", 0)}
        steps.append(step)
    return steps


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--perguntas", default=str(ROOT / "testset" / "perguntas_v0.csv"))
    p.add_argument("--out", default=str(ROOT / "runs" / f"perguntas_v0_{datetime.date.today()}.jsonl"))
    p.add_argument("--ids", help="only these ids, comma-separated")
    a = p.parse_args()

    qfile, out = pathlib.Path(a.perguntas), pathlib.Path(a.out)
    questions = list(csv.DictReader(qfile.open(encoding="utf-8")))
    if a.ids:
        questions = [q for q in questions if q["id"] in a.ids.split(",")]
    done = set()
    if out.exists():
        done = {r["id"] for r in map(json.loads, out.open(encoding="utf-8")) if not r["erro"]}
    todo = [q for q in questions if q["id"] not in done]
    run = {"modelo": agent.MODEL, "commit": git("rev-parse", "--short", "HEAD"),
           "alteracoes_por_commitar": bool(git("status", "--porcelain", "agent", "corpus")),
           "perguntas": qfile.name, "perguntas_sha256": hashlib.sha256(qfile.read_bytes()).hexdigest()}
    print(f"{len(todo)} por correr ({len(done)} já feitas) -> {out}")
    out.parent.mkdir(exist_ok=True)
    sut = agent.build_agent()

    for n, q in enumerate(todo, 1):
        t0, result, erro = time.time(), None, None
        for attempt in range(3):
            try:
                result = sut.invoke({"messages": [{"role": "user", "content": q["pergunta_pt"]}]},
                                    config={"run_name": q["id"], "tags": [out.stem],
                                            "metadata": {"id": q["id"], "medicamento": q["medicamento"]}})
                erro = None
                break
            except Exception as e:  # rate limits and provider errors are recorded, not fatal
                erro = f"{type(e).__name__}: {e}"
                if "per day" in str(e):  # daily token quota: nothing to gain by waiting a minute
                    print(f"Limite diário atingido em {q['id']}. Volta a correr mais tarde com o mesmo --out.")
                    return
                if "Error code: 429" in erro:  # per-minute limit: wait it out. 413 (request too large) never passes
                    time.sleep(60)
                else:
                    break
        steps = trace(result["messages"]) if result else []
        tokens = [s["tokens"] for s in steps if "tokens" in s]
        row = {"id": q["id"], "medicamento": q["medicamento"], "pergunta": q["pergunta_pt"],
               "resposta": steps[-1]["texto"] if steps and not erro else None,
               "erro": erro, "segundos": round(time.time() - t0, 1),
               "chamadas_modelo": len(tokens),
               "ferramentas": [c for s in steps for c in s.get("chamadas", [])],
               "tokens_entrada": sum(t["entrada"] for t in tokens), "tokens_saida": sum(t["saida"] for t in tokens),
               "tokens_cache": sum(t["cache"] for t in tokens),
               "quando": datetime.datetime.now().isoformat(timespec="seconds"), "execucao": run, "trace": steps}
        with out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"[{n}/{len(todo)}] {q['id']} {'ERRO ' + erro[:80] if erro else 'ok'} "
              f"({row['segundos']}s, {row['tokens_entrada']}+{row['tokens_saida']} tokens)")


if __name__ == "__main__":
    main()
