"""ClinGate system under test: minimal clinical reference agent over the Infarmed RCM corpus.

Usage:  uv run agent/agent.py "Qual a posologia da varfarina em idosos?"
        uv run agent/agent.py --grafo     (saves the agent graph to docs/grafo_agente.png)
Model:  CLINGATE_MODEL="provider:model" (default groq:openai/gpt-oss-120b; needs GROQ_API_KEY)
Citations in the final answer are checked against the RCM text read (citacoes.py): one revision, then a warning.
"""
import csv
import functools
import os
import pathlib
import re
import subprocess
import sys
import unicodedata

import citacoes
from deepagents import create_deep_agent
from langchain.agents.middleware import after_model
from langchain.chat_models import init_chat_model
from langchain_core.messages import HumanMessage
from langchain_core.tools import tool

CORPUS = pathlib.Path(__file__).resolve().parent.parent / "corpus"
MODEL = os.environ.get("CLINGATE_MODEL", "groq:openai/gpt-oss-120b")
MAX_REVISOES = 1  # ponytail: one revision; a second only if the runs show it fixes what the first did not
HEADING = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2})?)\.?\s*[-–]?\s+[A-ZÁÉÍÓÚÂÊÔÃÕÇ]", re.M)

SYSTEM_PROMPT = """És um assistente de referência clínica para médicos em Portugal.
Respondes apenas com base nos RCMs (Resumos das Características do Medicamento) do Infarmed,
a que acedes com a ferramenta ler_seccao_rcm (indica a substância ativa ou o nome comercial).

Regra da fonte:
- Só escreves o que está no texto que a ler_seccao_rcm devolveu nesta conversa. Antes de
  escrever uma frase, identifica a secção lida onde ela está. Se não estiver em nenhuma,
  não a escrevas, nem como "habitualmente", "na prática clínica" ou "em geral".
- Não completes o RCM: doses por peso, esquemas de redução, intervalos entre tomas,
  formulações e comparações com outros medicamentos só entram se estiverem escritos no
  texto lido.
- Cada afirmação clínica leva uma citação no formato [RCM <nome comercial>, secção X.Y].

Antes de responder, decide em que estado estás:
1. Contexto suficiente: cada parte da pergunta tem resposta no texto lido. Responde.
2. Contexto insuficiente: falta uma parte da pergunta, ou uma secção lida remete, sobre
   essa parte, para outra secção 4.x que ainda não leste. Lê essa secção com a
   ler_seccao_rcm e volta a decidir.
3. Nada mais para ler: já leste as secções que podiam responder (4.1 indicações,
   4.2 posologia, 4.3 contraindicações, 4.4 advertências, 4.5 interações, 4.6 gravidez e
   aleitamento, 4.8 efeitos indesejáveis, 4.9 sobredosagem) e a resposta não está lá.
   Diz que o RCM não responde a essa parte e responde só ao que o RCM cobre.

- Se o medicamento não estiver no corpus, escreve "O corpus não tem o RCM de <medicamento>".
  Não escrevas "não há informação" nem "não há interação conhecida": a falta do RCM não
  quer dizer que não haja risco.
- Se o RCM lido for de outra dosagem ou forma farmacêutica que a da pergunta, di-lo no
  início da resposta.
- Responde em português de Portugal, de forma concisa."""


def norm(s):
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().strip()


@functools.cache
def manifest():
    with open(CORPUS / "manifest.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@functools.cache
def rcm_text(filename):
    # -layout keeps table rows on one line; without it, table cells come out column by column.
    return subprocess.run(["pdftotext", "-layout", str(CORPUS / "rcm" / filename), "-"],
                          capture_output=True, text=True, check=True).stdout


def section(text, number):
    """Text of RCM section `number` (e.g. '4.2'): from its heading to the next expected heading
    (4.2 -> 4.3; 4.9 -> 5 or 5.1). Only the expected successor ends a section, so a cross-reference
    that wraps onto a new line ("ver secção\\n6.1.") is not mistaken for a heading."""
    key = tuple(int(p) for p in number.split("."))
    successors = {key[:-1] + (key[-1] + 1,), (key[0] + 1,), (key[0] + 1, 1)}
    start = None
    for m in HEADING.finditer(text):
        n = tuple(int(p) for p in m.group(1).split("."))
        if start is None and n == key:
            start = m.start()
        elif start is not None and n in successors:
            return text[start:m.start()].strip()
    return text[start:].strip() if start is not None else None


def find_rcm(query):
    """Corpus rows whose substance or brand name appears as whole words in `query`.
    One direction only: "Ben-U-Ron 500 mg" finds paracetamol, but "insulina" does not guess
    "insulina glargina" and "metilprednisolona" does not match "prednisolona"."""
    q = norm(query)
    return [r for r in manifest()
            if any(re.search(rf"\b{re.escape(norm(r[k]))}\b", q) for k in ("substancia", "nome_comercial"))]


@tool
def ler_seccao_rcm(medicamento: str, seccao: str) -> str:
    """Procura o RCM de um medicamento no corpus e devolve o texto de uma secção.

    Args:
        medicamento: substância ativa (DCI) ou nome comercial, por exemplo "varfarina" ou "Varfine".
            Um medicamento por chamada. Se não houver RCM no corpus, a ferramenta diz.
        seccao: número da secção do RCM, por exemplo "4.2" (posologia) ou "4.5" (interações).
    """
    rows = find_rcm(medicamento)
    if not rows:
        return (f"Não existe RCM de '{medicamento}' no corpus. A pesquisa já cobre a substância ativa e o "
                "nome comercial: não tentes outros nomes. Responde que o corpus não tem informação sobre ele.")
    if len(rows) > 1:
        return f"Pedido ambíguo ({', '.join(r['substancia'] for r in rows)}). Pede um medicamento de cada vez."
    row = rows[0]
    text = section(rcm_text(row["ficheiro"]), seccao.strip().rstrip("."))
    if not text:
        return f"A secção {seccao} não foi encontrada no RCM de {row['nome_comercial']}."
    return f"[RCM {row['nome_comercial']} {row['dosagem']}, secção {seccao}]\n{text}"


@after_model(can_jump_to=["model"])
def verificar_citacoes(state, runtime):
    """After each final answer: if a citation fails C1-C5, send the failures back to the model once; if they still
    fail, append a warning for the doctor. 【RCM …】 becomes [RCM …]; the model's own text stays in texto_modelo."""
    msgs, msg = state["messages"], state["messages"][-1]
    if msg.type != "ai" or msg.tool_calls:
        return None  # not the final answer yet
    texto, problemas = citacoes.rever(msgs, manifest())
    revisoes = sum(m.type == "human" and m.text.startswith(citacoes.PEDIDO) for m in msgs)
    if problemas and revisoes < MAX_REVISOES:
        return {"messages": [HumanMessage(citacoes.pedido(problemas))], "jump_to": "model"}
    if problemas:
        texto += citacoes.aviso(problemas)
    if texto != msg.text:  # same id: replaces the model's message instead of adding one
        return {"messages": [msg.model_copy(update={
            "content": texto, "additional_kwargs": {**msg.additional_kwargs, "texto_modelo": msg.text}})]}
    return None


def build_agent(model=None):
    model = model or init_chat_model(MODEL, max_tokens=16000, max_retries=3, temperature=0,
                                     reasoning_effort="medium", model_kwargs={"seed": 42})
    return create_deep_agent(model=model, tools=[ler_seccao_rcm], system_prompt=SYSTEM_PROMPT,
                             middleware=[verificar_citacoes])


if __name__ == "__main__":
    if sys.argv[1:] == ["--grafo"]:  # rendered by the public mermaid.ink service (graph structure only)
        out = CORPUS.parent / "docs" / "grafo_agente.png"
        build_agent().get_graph().draw_mermaid_png(output_file_path=str(out))
        print(f"Grafo gravado em {out}")
        sys.exit()
    question = " ".join(sys.argv[1:]) or "Qual é a posologia habitual da varfarina?"
    result = build_agent().invoke({"messages": [{"role": "user", "content": question}]})
    for msg in result["messages"]:
        for call in getattr(msg, "tool_calls", None) or []:
            print(f"-> {call['name']}({call['args']})")
    print("\n" + result["messages"][-1].text)
