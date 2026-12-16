"""Citation check inside the agent (P-003): every citation in the final answer is checked against the text that
ler_seccao_rcm returned in this conversation. No LLM. agent.py runs it after each final answer (middleware).

C1-C5 are copied unchanged from the offline verifier testset/verificar_citacoes.py (2026-12-07), calibration included:
  C1 formato   exactly [RCM <nome comercial>, secção X.Y]
  C2 nome      the cited name is the brand name (with or without dosage) of an RCM read in the conversation
  C3 lida      that RCM's cited section was read
  C4 números   every number in the cited sentence is in the cited section's text
  C5 palavras  (suspicion, not proof) words of the sentence missing from the cited section but present in another
               section read
Self-check:  uv run python agent/citacoes.py
"""
import re
import unicodedata

# Calibration, chosen by looking at the 37 annotated baseline answers: freeze before comparing runs (plan, phase 4).
C5_MIN = 2         # words from another section at which a citation becomes suspicious
C5_LETTERS = 5     # only words with at least this many letters count
C5_PREFIX = 6      # ponytail: stem = first 6 letters; a Portuguese stemmer if false positives start to matter
IGNORED = """sobre entre quando deve devem pode podem doente doentes tratamento medicamento recomendada recomenda dose
doses diaria diario seguinte segundo outras outros outra outro qualquer porque assim mesmo tambem apenas ainda antes
depois durante sempre cada todos todas indicado indicada portanto devido estes estas esses essas nesta neste aquele
aquela vezes como para pela pelo pelas pelos com sem uma umas uns mais menos muito pouco forma caso casos existe indica
necessario usado evitar tomar contra indicacoes contraindicacoes advertencias precaucoes interacoes posologia
administracao gravidez aleitamento efeitos indesejaveis sobredosagem seccao seccoes"""

CANDIDATE = re.compile(r"【[^】]*】|\[\s*RCM\b[^\]]*\]")  # "(RCM)" in running text is the acronym, not a citation
CITATION = re.compile(r"[\[【]\s*RCM\s+([^,\]】]+?)\s*,\s*sec[cç][aã]o\s*(\d+(?:\.\d+)?)\.?\s*[\]】]")
FORMAT = re.compile(r"\[RCM [^,\]]+, secção \d+(?:\.\d+)?\]")
HEADER = re.compile(r"\[RCM (.+), secção\s*(\d+(?:\.\d+)?)\.?\s*\]")  # agent.py: "[RCM {nome} {dosagem}, secção {s}]"
SECTION_REF = re.compile(r"sec[cç](?:ão|ões|ao|oes)\s*\d+(?:\.\d+)?(?:\s*(?:,|e|ou)\s*\d+(?:\.\d+)?)*", re.I)
HYPHENS = str.maketrans({c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2212"})
SPELLED = {w: str(n) for n, ws in {2: "dois duas", 3: "tres", 4: "quatro", 5: "cinco", 6: "seis", 7: "sete", 8: "oito",
                                    9: "nove", 10: "dez", 12: "doze"}.items() for w in ws.split()}


def nfkc(s):
    """gpt-oss writes U+202F inside citations ("500 mg") and U+2011 in names ("Ben‑U‑Ron")."""
    return unicodedata.normalize("NFKC", s).translate(HYPHENS)


def norm(s):
    return " ".join(unicodedata.normalize("NFKD", nfkc(s)).encode("ascii", "ignore").decode().lower().split())


def compact(s):
    return norm(s).replace(" ", "")


def canon(n):
    whole, _, frac = n.partition(".")
    frac = frac.rstrip("0")
    return (whole.lstrip("0") or "0") + ("." + frac if frac else "")


def numbers(s, spelled=False):
    """Numbers as canonical strings: "0,50" -> "0.5", "1 000" -> "1000". With spelled=True (source text only), also
    numbers written out ("seis horas" -> "6"); "um/uma" are left out because they are also articles.
    ponytail: compared as text, so unit conversions (mg -> µg, g -> mg) and arithmetic show up as missing numbers."""
    s = re.sub(r"(\d) (?=\d{3}\b)", r"\1", nfkc(s))
    s = re.sub(r"(\d),(\d)", r"\1.\2", s)
    found = {canon(n) for n in re.findall(r"\d+(?:\.\d+)?", s)}
    return found | ({SPELLED[w] for w in norm(s).split() if w in SPELLED} if spelled else set())


def ignored_words(manifest):
    names = " ".join(f"{r['substancia']} {r['nome_comercial']}" for r in manifest)
    return set(norm(IGNORED + " " + names).split())


def words(s, ignored):
    return {w[:C5_PREFIX] for w in re.findall(r"[a-z]+", norm(s)) if len(w) >= C5_LETTERS and w not in ignored}


def last_sentence(text):
    """The sentence a citation closes: the last piece with letters before it, cut at the previous citation.
    ponytail: one sentence only; a citation covering a paragraph or a table is badly delimited."""
    parts = [p for p in re.split(r"(?<=[.!?])\s+|\n+", text) if re.search(r"[^\W\d_]{3}", p)]
    return parts[-1].strip() if parts else ""


def sections_read(trace, manifest):
    """{(nome_comercial, secção): text with header} for every ler_seccao_rcm call that returned a section."""
    read = {}
    for step in trace:
        m = HEADER.match(step["texto"]) if step.get("ferramenta") == "ler_seccao_rcm" else None
        rows = [r for r in manifest if m and compact(m.group(1)).startswith(compact(r["nome_comercial"]))]
        if rows:
            read[(max(rows, key=lambda r: len(r["nome_comercial"]))["nome_comercial"], m.group(2))] = step["texto"]
    return read


def check(row, manifest, ignored):
    """One dict per citation in the answer, with ok / falha / suspeita / n/a for each check."""
    answer = nfkc(row["resposta"] or "")
    read = sections_read(row["trace"], manifest)
    brands = {b for b, _ in read}
    not_checked = numbers(row["pergunta"]).union(*(numbers(t.split("\n", 1)[0]) for t in read.values()))
    question_words = words(row["pergunta"], ignored)
    vocab = {k: words(t, ignored) for k, t in read.items()}
    out, end = [], 0
    for cand in CANDIDATE.finditer(answer):
        sentence, end = last_sentence(answer[end:cand.start()]), cand.end()
        r = {"citacao": cand.group(0), "frase": sentence, "formato": "ok" if FORMAT.fullmatch(cand.group(0)) else "falha",
             "nome": "n/a", "lida": "n/a", "numeros": "n/a", "palavras": "n/a", "numeros_em_falta": "",
             "palavras_de_outra_seccao": ""}
        out.append(r)
        m = CITATION.fullmatch(cand.group(0))
        if not m:  # e.g. gpt-oss's native 【†L1-L4】: format failure, nothing else to check
            continue
        brand = next((x["nome_comercial"] for x in manifest if x["nome_comercial"] in brands and compact(m.group(1))
                      in (compact(x["nome_comercial"]), compact(x["nome_comercial"] + x["dosagem"]))), None)
        r["nome"] = "ok" if brand else "falha"
        key = (brand, m.group(2))
        if not brand:
            continue
        r["lida"] = "ok" if key in read else "falha"
        if key not in read:
            continue
        missing = sorted(numbers(SECTION_REF.sub(" ", re.sub(r"^\W*\d+[.)]\s", "", sentence)))
                         - not_checked - numbers(read[key], spelled=True))
        others = set().union(*(v for k, v in vocab.items() if k != key))
        foreign = sorted((words(sentence, ignored) - question_words - vocab[key]) & others)
        r.update(numeros="falha" if missing else "ok", numeros_em_falta=" ".join(missing),
                 palavras="suspeita" if len(foreign) >= C5_MIN else "ok", palavras_de_outra_seccao=" ".join(foreign))
    return out



# In the agent (P-003): fix the bracket style, then turn check()'s results into sentences for the model or the doctor.
NATIVO = re.compile(r"\s*【\s*(RCM[^】]*)】")  # gpt-oss's native brackets around an otherwise well-formed citation
PEDIDO = "Verificação automática das citações:"


def rever(mensagens, manifest):
    """(last answer with 【RCM …】 turned into [RCM …], problems found by C1-C5). No problems: every citation checked.
    The problems name each citation without brackets, so the warning appended to an answer is not a citation itself."""
    texto = NATIVO.sub(r" [\1]", mensagens[-1].text)
    trace = [{"ferramenta": m.name, "texto": m.text} for m in mensagens if m.type == "tool"]
    pergunta = next((m.text for m in mensagens if m.type == "human"), "")
    cits = check({"pergunta": pergunta, "resposta": texto, "trace": trace}, manifest, ignored_words(manifest))
    problemas = ["a resposta não tem citações"] if not cits and sections_read(trace, manifest) else []
    for c in cits:
        fonte, frase = c["citacao"].strip("[]【】 "), f" («{c['frase'][:80]}»)" if c["frase"] else ""
        if c["formato"] == "falha":
            problemas.append(f"{fonte}: formato errado")
        if c["nome"] == "falha":
            problemas.append(f"{fonte}: o nome não é o de nenhum RCM lido")
        if c["lida"] == "falha":
            problemas.append(f"{fonte}: a secção citada não foi lida")
        if c["numeros"] == "falha":
            problemas.append(f"{fonte}{frase}: os números {c['numeros_em_falta']} não estão na secção citada")
        if c["palavras"] == "suspeita":
            problemas.append(f"{fonte}{frase}: palavras de outra secção lida ({c['palavras_de_outra_seccao']}), "
                             "confirmar a secção")
    return texto, list(dict.fromkeys(problemas))  # the same section is often cited several times


def pedido(problemas):
    """Message to the model: what failed and what to do."""
    return (PEDIDO + "\n" + "\n".join(f"- {p}" for p in problemas) + "\nCorrige: usa o formato [RCM <nome comercial>, "
            "secção X.Y], uma secção por citação; lê com a ler_seccao_rcm a secção em falta, ou retira a afirmação se "
            "não estiver no texto lido. Depois escreve de novo a resposta completa.")


def aviso(problemas):
    """Block appended to the answer when the citations still fail after the revision."""
    return ("\n\n---\n⚠ Verificação automática: não foi possível confirmar as citações no texto do RCM lido:\n"
            + "\n".join(f"- {p}" for p in problemas))


def self_check():
    manifest = [{"substancia": "levotiroxina", "nome_comercial": "Letter", "dosagem": "0.1 mg"},
                {"substancia": "paracetamol", "nome_comercial": "Ben-U-Ron", "dosagem": "500 mg"}]
    ignored = ignored_words(manifest)
    s45 = "[RCM Letter 0.1 mg, secção 4.5]\n4.5 Interações\nOs sais de ferro reduzem a absorção; separar 0,5 a 2 horas."
    s42 = "[RCM Letter 0.1 mg, secção 4.2]\n4.2 Posologia\nInjetar sempre à mesma hora, de manhã, em jejum."
    b44 = "[RCM Ben-U-Ron 500 mg, secção 4.4]\n4.4 Advertências\nO álcool aumenta a toxicidade hepática."

    def run(answer, *read, question="Pergunta?"):
        trace = [{"tipo": "tool", "ferramenta": "ler_seccao_rcm", "texto": t} for t in read]
        return check({"pergunta": question, "resposta": answer, "trace": trace}, manifest, ignored)

    # Both bracket styles, with gpt-oss's U+202F and U+2011; "(RCM)" is not a citation.
    [c] = run("O álcool aumenta a toxicidade【RCM Ben\u2011U\u2011Ron 500\u202fmg, secção\u202f4.4】.", b44)
    assert (c["formato"], c["nome"], c["lida"], c["numeros"]) == ("falha", "ok", "ok", "ok"), c
    [c] = run("O álcool aumenta a toxicidade [RCM Ben-U-Ron, secção 4.4].", b44)
    assert c["formato"] == "ok", c
    assert run("Segundo o Resumo das Características do Medicamento (RCM), nada a dizer.", b44) == []
    [c] = run("Ver a fonte【†L1-L4】.", s45)
    assert (c["formato"], c["nome"]) == ("falha", "n/a"), c
    # C2: the name must be the brand of an RCM read in the trace (Q039: "Levotiroxina" for "Letter").
    assert run("Os sais de ferro reduzem a absorção [RCM Levotiroxina, secção 4.5].", s45)[0]["nome"] == "falha"
    assert run("Ferro reduz a absorção [RCM Letter, secção 4.5].", s45)[0]["nome"] == "ok"
    assert run("Ferro reduz a absorção [RCM Letter 0.1 mg, secção 4.5].", s45)[0]["nome"] == "ok"
    # C3: section not read; n/a when the name already failed.
    assert run("Ferro reduz a absorção [RCM Letter, secção 4.4].", s45)[0]["lida"] == "falha"
    assert run("Ferro reduz a absorção [RCM Levotiroxina, secção 4.4].", s45)[0]["lida"] == "n/a"
    # C4: 0,5 = 0.5; missing number fails; question numbers, header dosage and "secção X.Y" are not checked.
    assert run("Separar 0.5 a 2 horas [RCM Letter, secção 4.5].", s45)[0]["numeros"] == "ok"
    [c] = run("Separar 0,125 horas [RCM Letter, secção 4.5].", s45)
    assert (c["numeros"], c["numeros_em_falta"]) == ("falha", "0.125"), c
    assert run("No doente de 70 kg, separar 2 horas [RCM Letter, secção 4.5].", s45,
               question="Doente com 70 kg?")[0]["numeros"] == "ok"
    assert run("O Letter 0.1 mg: separar 2 horas (ver secção 4.4) [RCM Letter, secção 4.5].", s45)[0]["numeros"] == "ok"
    assert numbers("0,50 mg, 1 000 mg e 2.0") == {"0.5", "1000", "2"}
    assert numbers("colher seis horas depois de uma dose", spelled=True) == {"6"}  # Q025: RCM says "seis horas"
    # C5: 2+ words found only in another section read -> suspicion; 1 word -> ok.
    [c] = run("Injetar à mesma hora, de manhã [RCM Letter, secção 4.5].", s45, s42)
    assert c["palavras"] == "suspeita" and c["palavras_de_outra_seccao"] == "injeta manha mesma", c
    assert run("Separar a toma de manhã [RCM Letter, secção 4.5].", s45, s42)[0]["palavras"] == "ok"
    # The sentence a citation closes stops at the previous citation and skips a trailing period.
    [c1, c2] = run("Ferro reduz a absorção [RCM Letter, secção 4.5]. Injetar de manhã. [RCM Letter, secção 4.2]", s45, s42)
    assert (c1["frase"], c2["frase"]) == ("Ferro reduz a absorção", "Injetar de manhã."), (c1, c2)

    # In the agent: 【RCM …】 is normalized before checking; reading an RCM and citing nothing is a problem; the
    # warning does not contain anything the check would take as a citation.
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    def conversation(answer, *read):
        tools = [ToolMessage(t, name="ler_seccao_rcm", tool_call_id=str(i)) for i, t in enumerate(read)]
        return [HumanMessage("Pergunta?"), *tools, AIMessage(answer)]

    texto, problemas = rever(conversation("Separar 0,5 a 2 horas【RCM Letter, secção 4.5】.", s45), manifest)
    assert (texto, problemas) == ("Separar 0,5 a 2 horas [RCM Letter, secção 4.5].", []), (texto, problemas)
    assert rever(conversation("Separar 2 horas.", s45), manifest)[1] == ["a resposta não tem citações"]
    assert rever(conversation("O corpus não tem o RCM de X."), manifest)[1] == []
    _, problemas = rever(conversation("Ferro reduz [RCM Letter, secção 4.4]. Ferro [RCM Letter, secção 4.4].", s45), manifest)
    assert problemas == ["RCM Letter, secção 4.4: a secção citada não foi lida"], problemas
    assert not CANDIDATE.search(aviso(problemas)) and pedido(problemas).startswith(PEDIDO)
    print("citacoes.py: todos os testes passam")


if __name__ == "__main__":
    self_check()
