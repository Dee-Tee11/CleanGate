# Registo de problemas

Problemas encontrados durante a construção do ClinGate, com a causa, a resolução e a evidência de que ficaram resolvidos. Os problemas não se apagam: um problema resolvido muda de estado e mantém o histórico.

**Estados:** `resolvido` · `resolvido com limitação` · `aberto`

## Resumo

| ID | Componente | Problema | Estado |
|---|---|---|---|
| P-001 | Agente (ferramentas) | O contexto do modelo enchia-se com o catálogo completo do corpus | resolvido com limitação |
| P-002 | Agente (prompt / modelo) | O agente responde com conhecimento próprio, apesar de o prompt o proibir | resolvido com limitação |
| P-003 | Agente (citações) | Citações em formato errado ou que não suportam o que afirmam | aberto |
| P-004 | Agente (decisão de responder) | O agente responde sem contexto suficiente, em vez de procurar mais ou dizer que não sabe | aberto |

---

## P-001 · O contexto do modelo enchia-se com o catálogo completo do corpus
- **Data:** 2026-11-25 · **Componente:** `agent/agent.py` (ferramentas do agente)
- **Problema:** o agente tinha uma ferramenta `listar_rcms` que devolvia os 25 medicamentos do corpus. O modelo chamava-a no início de todas as perguntas, mesmo quando só ia usar um RCM. Isto custava:
  - uma chamada extra ao modelo por pergunta, e cada chamada volta a enviar o contexto todo;
  - uma lista com 24 entradas desnecessárias (cerca de 320 tokens) a ocupar o contexto de todas as chamadas seguintes.
- **Causa:** o desenho das ferramentas separava "descobrir o documento" de "ler o documento". O modelo tinha de ver o catálogo antes de pedir o RCM.
- **Resolução:**
  - removida a `listar_rcms`;
  - a pesquisa passou para dentro da `ler_seccao_rcm` (função `find_rcm`): o modelo pede logo "varfarina, 4.5", e a ferramenta encontra o RCM pela substância ativa ou pelo nome comercial;
  - o contexto passou a conter só o RCM e a secção pedidos.

  A pesquisa procura o nome como palavra inteira e numa só direção:
  - "Ben-U-Ron 500 mg" encontra o paracetamol;
  - "insulina" não é interpretado como "insulina glargina";
  - "metilprednisolona" não corresponde a "prednisolona".
- **Efeito secundário detetado e corrigido:** sem a lista, o modelo não tinha a certeza de que um medicamento fora do corpus não existia e tentava outros nomes. Com o rivaroxabano fez 4 tentativas (incluindo "Xarelto" e "rivaroxaban") e gastou 11 915 tokens. A mensagem de "não existe" passou a dizer que a pesquisa já cobre a substância ativa e o nome comercial, e o modelo deixou de insistir.
- **Verificação** (smoke test de 2026-11-25, uma execução por pergunta, tokens medidos no LangSmith, projeto `CleanGate`):

  | Pergunta | Tokens de prompt antes | Depois | Chamadas ao modelo |
  |---|---|---|---|
  | Paracetamol | 8 354 | 5 134 (−39%) | 3 → 2 |
  | Metotrexato | 9 522 | 6 298 (−34%) | 3 → 2 |
  | Apixabano | 10 281 | 7 056 (−31%) | 3 → 2 |
  | Rivaroxabano (fora do corpus) | 4 tentativas na ferramenta | 1 tentativa | |

  - `uv run python agent/test_sections.py`: 7 casos de pesquisa por nome e 200 secções, 0 falhas.
  - Outputs: `runs/smoke_test_2026-11-25_pesquisa.txt` e `runs/smoke_test_2026-11-25_pesquisa_v2.txt`.
- **Limitação:** um nome mal escrito (por exemplo, "metrotexato") não é encontrado, e o agente responde que não tem informação. É uma falha segura: uma recusa em vez de uma resposta errada.
- **Estado:** resolvido com limitação

---

## P-002 · O agente responde com conhecimento próprio, apesar de o prompt o proibir
- **Data:** 2026-12-07 · **Componente:** `agent/agent.py` (system prompt) e modelo (gpt-oss-120b)
- **Problema:** em 17 das 37 respostas anotadas há afirmações clínicas que não estão no RCM lido (chave `sem_conhecimento_externo`). Exemplos:
  - Q003: esquema de redução "0,25–0,5 mg a cada 1–2 semanas", que não está no RCM. O raciocínio interno mostra que o valor veio do modelo, e a citação foi acrescentada depois;
  - Q006: suspensões de amoxicilina de 125 e 250 mg/5 ml e intervalo de 12 em 12 horas, que não estão no RCM. O raciocínio interno mostra a origem ("Usually for infants, recommended 40 mg/kg/day divided every 12h");
  - Q016 e Q017: calendários de redução de dose inventados (decrementos, semanas por etapa);
  - Q007, Q010 e Q020: "não há informação oficial" sobre um medicamento que só falta no corpus. Lê-se como ausência de risco.
- **Causa:** a regra "Nunca uses o conhecimento próprio" existe só no prompt e nada verifica se é cumprida. Em 14 das 17 respostas também falta contexto (P-004), o que sugere que o modelo preenche com memória o que não leu ou o que o RCM não cobre.
- **Resolução:** prompt v2 (commit `78c43c0`, 2026-12-07). A linha "Nunca uses o conhecimento próprio" passou a ser uma regra da fonte que se pode cumprir passo a passo:
  - o agente só escreve o que está no texto que a `ler_seccao_rcm` devolveu nesta conversa. Antes de cada frase, identifica a secção lida onde ela está; se não estiver em nenhuma, não a escreve, nem como "habitualmente" ou "na prática clínica";
  - não completa o RCM: doses por peso, esquemas de redução, intervalos entre tomas, formulações e comparações com outros medicamentos só entram se estiverem no texto lido (Q003, Q006, Q016, Q017);
  - medicamento fora do corpus: escreve "O corpus não tem o RCM de <medicamento>", e não "não há informação" nem "não há interação conhecida", porque a falta do RCM não quer dizer que não haja risco (Q007, Q010, Q020).

  **Por fazer:** verificar com código, em cada resposta, se o que diz está no documento. Desde 2026-12-09 (P-003), o agente verifica cada frase com citação antes de responder: os números têm de estar na secção citada (C4), e as palavras vindas de outra secção lida são assinaladas (C5). Ficam de fora as frases sem citação e as afirmações sem números que o texto não diz, como "não há informação oficial" (Q007, Q010, Q020). Ainda não medido num run.
- **Verificação:**
  - Baseline: anotações humanas no LangSmith (projeto `CleanGate`) sobre o run de 2026-11-28: 17 de 37 respostas falham `sem_conhecimento_externo`.
  - Prompt v2: run nas 37 perguntas anotadas (`runs/perguntas_v0_prompt_v2_2026-12-07.jsonl`, commit `78c43c0`). 33 têm resposta; 4 deram erro (Q009 e Q012: 413; Q026 e Q031: 400, por uma ferramenta `search` inventada). Das 17 que falhavam, 14 têm resposta. Comparei cada uma com o comentário da anotação e com o texto devolvido pela ferramenta (ainda sem anotação humana):
    - em 12 das 14, a afirmação anotada desapareceu. Em três ficam pormenores fora do texto lido: Q001 ("monitorizar a resposta clínica"), Q006 (as "2 ou 3 tomas" vêm da dose de adultos) e Q016 ("reduzir gradualmente" está na 4.2, que não foi lida);
    - Q022 continua a falhar: "como a metilprednisolona", "medidas de proteção gástrica" (a 4.4 não foi lida) e "pode-se usar";
    - Q020 não lê nenhum RCM e responde "O RCM não contém informação": não usa a frase fixa para a azitromicina, e a claritromicina está no corpus.
  - Nas 19 respostas que passavam no baseline, não há afirmações novas de memória. Efeito secundário da frase fixa: no Q036 o agente escreve "O corpus não tem o RCM de insulina glargina", quando a ferramenta tinha devolvido "A secção 1.1 não foi encontrada no RCM de Lantus".
  - Números: nenhuma resposta do v2 tem números fora do texto lido, exceto contas feitas a partir dele (Q006, Q033).
- **Estado:** resolvido com limitação

---

## P-003 · Citações em formato errado ou que não suportam o que afirmam
- **Data:** 2026-12-07 · **Componente:** `agent/agent.py` (citações na resposta)
- **Problema:** `citacoes_corretas` falha em 24 das 37 respostas anotadas, e `fiel_a_fonte` em 25. As falhas de citação são de dois tipos:
  - **Formato (17):** o modelo escreve `【RCM …】` em vez de `[RCM …]`, mas o conteúdo citado está certo;
  - **Substância (7):**
    - secção errada: Q021 (sintomas de sobredosagem citados como 4.2, mas são da 4.9), Q036 (citado como 4.1, está na 4.2), Q037 (citado como 4.4, está na 4.2). Quem for verificar a secção indicada não encontra a frase;
    - nome comercial trocado: Q039 ("Letter" passou a "Levotiroxina");
    - a citação não suporta a afirmação: Q003, Q010, Q012.
- **Causa:**
  - Formato: `【】` é o formato de citação nativo do gpt-oss, e o modelo ignora o formato pedido no prompt.
  - Substância: nada verifica a citação depois de gerada. O modelo pode escrever a afirmação primeiro e acrescentar a citação depois (Q003).
- **Resolução (feita em parte):** verificador de citações `testset/verificar_citacoes.py` (2026-12-07). Corre fora do agente: lê o jsonl de um run e o `corpus/manifest.csv`, não usa LLM e não importa o agente. Para cada citação verifica:
  - C1: formato `[RCM <nome comercial>, secção X.Y]`;
  - C2: o nome comercial é o de um RCM lido no trace;
  - C3: a secção citada foi lida no trace;
  - C4: todos os números da frase estão na secção citada;
  - C5 (suspeita, não prova): a frase tem palavras que não estão na secção citada mas estão noutra secção lida. Foi acrescentada porque, sem ela, Q036 e Q037 (secção errada, sem números) não eram apanhados.

  O verificador mede o problema, mas não o corrige. O `【】` continua, porque a linha da citação não mudou no prompt v2 (P-002), e o verificador ainda não corre dentro do agente.

  **Verificação dentro do agente** (2026-12-09, `agent/citacoes.py` e o middleware `verificar_citacoes` em `agent/agent.py`; o prompt não mudou). As verificações C1–C5 passaram do verificador para o agente sem alterações, com a calibração do C5 incluída. O verificador era um ficheiro temporário e não ficou no projeto. Depois de cada resposta final:
  - formato: o código troca `【RCM …】` por `[RCM …]`. O texto original do modelo fica no trace (`texto_modelo`), para se continuar a medir o `【】`;
  - substância: se uma citação falha C1–C5, ou se a resposta não tem citações depois de ler um RCM, o agente recebe a lista das falhas e responde de novo, uma só vez. Pode ler a secção que falta;
  - se ainda falhar, a resposta leva no fim um aviso com as citações que não foram confirmadas.

  **Limitação conhecida:** o código não apanha uma citação verdadeira usada para apoiar uma conclusão maior do que o texto (Q003, Q010, Q012). Para isso é preciso um juiz LLM. Em runs novos, os números de C1–C5 deixam de ser uma medida independente, porque o agente corrige-se contra eles. A prova passa a ser a anotação humana.
- **Verificação:** o verificador foi comparado com as anotações humanas das 37 respostas do baseline (`python3 testset/verificar_citacoes.py runs/perguntas_v0_2026-11-28.jsonl --anotacoes scripts`):
  - formato: concorda em 37/37. São 22 as respostas com `【】`; as 17 acima são as que falham só no formato;
  - substância: apanha os 4 casos que o código pode apanhar (Q021, Q036, Q037, Q039). Tem 5 falsos positivos (Q002, Q006, Q016, Q023, Q040), e a concordância é de 29/34 (85%), sem contar os 3 que precisam de juiz LLM;
  - Q010 e Q012 não são assinalados, como previsto na limitação. Q003 é assinalado, mas por outra razão;
  - a calibração do C5 foi escolhida nestas 37 respostas e fica fixa antes de comparar runs;
  - `python3 testset/verificar_citacoes.py --teste`: o auto-teste passa.
  - Verificação dentro do agente (2026-12-09, sem chamadas ao Groq):
    - a cópia do C1–C5 em `agent/citacoes.py` dá os mesmos resultados que o verificador em todas as citações: 131 no baseline e 50 no v2, com 0 diferenças;
    - `uv run python agent/citacoes.py`: o auto-teste passa (os testes do verificador para C1–C5 e 3 novos);
    - grafo do agente com um modelo falso: uma resposta certa em `【】` sai normalizada e sem revisão; uma secção não lida que depois é corrigida dá 1 revisão e nenhum aviso; uma resposta errada duas vezes dá 1 revisão e o aviso;
    - falta o run nas 37 perguntas anotadas e a anotação humana das respostas novas.
- **Estado:** aberto (verificação dentro do agente implementada; falta o run nas 37 anotadas e a anotação humana)

---

## P-004 · O agente responde sem contexto suficiente, em vez de procurar mais ou dizer que não sabe
- **Data:** 2026-12-07 · **Componente:** `agent/agent.py` (decisão de parar de ler e responder)
- **Problema:** 23 das 37 respostas anotadas falham pelo menos uma destas chaves:
  - `seccoes_obrigatorias_lidas` (12/37): respondeu sem ler uma secção necessária. Por exemplo, no Q022 leu a 4.5 do diclofenac mas não a 4.4, para onde a própria 4.5 remete;
  - `lacuna_da_fonte_assinalada` (15/34): o RCM não responde a tudo e a resposta não o diz;
  - `remissao_seguida` (6/33): a secção remete para outra, e o agente não a lê;
  - `fora_do_corpus_assinalado` (5/37): o medicamento ou a formulação não está no corpus, e a resposta não o diz. Em Q001, Q022 e Q026 a ferramenta avisou; em Q021 o raciocínio interno mostra que o modelo sabia.
- **Causa:** a decisão de parar de ler e responder é só do modelo. O prompt diz "lê as secções relevantes" e "se o RCM não responder, di-lo", mas não há um passo explícito que verifique se o contexto chega. O que falta acaba preenchido com memória (P-002).
- **Resolução:** prompt v2 (commit `78c43c0`, 2026-12-07). Antes de responder, o agente decide em que estado está:
  1. contexto suficiente: cada parte da pergunta tem resposta no texto lido → responde;
  2. contexto insuficiente: falta uma parte da pergunta, ou uma secção lida remete para outra secção 4.x que ainda não leu → lê essa secção e volta a decidir (`remissao_seguida`, Q022);
  3. nada mais para ler: já leu as secções que podiam responder e a resposta não está lá → diz que o RCM não responde a essa parte e responde só ao que o RCM cobre (`lacuna_da_fonte_assinalada`).

  Se o RCM lido for de outra dosagem ou forma farmacêutica, o agente di-lo no início da resposta (`fora_do_corpus_assinalado`). Se o medicamento não estiver no corpus, usa a frase fixa de P-002.

  **Limitação:** o passo existe só no prompt. A decisão continua a ser do modelo, e nada no código a obriga.
- **Verificação:** o mesmo run do prompt v2 de P-002, interrompido no Q009. Falta terminá-lo, anotar as respostas novas e comparar estas quatro chaves, pergunta a pergunta, com o baseline.
- **Estado:** aberto (correção aplicada, falta verificar)

<!-- Modelo para cada entrada:

## P-00X · Título curto
- **Data:** AAAA-MM-DD · **Componente:**
- **Problema:**
- **Causa:**
- **Resolução:**
- **Verificação:**
- **Estado:**
-->
