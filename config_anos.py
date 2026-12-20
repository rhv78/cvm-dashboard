"""
Regras de cada ano do dashboard.

Cada ano tem o seu bloco. A rentabilidade de um ano parte do fechamento de
31/12 do ano anterior. Para comecar um ano novo, copie o bloco do ano anterior,
tire o que nao vale mais (incorporacoes, fundos encerrados) e zere os
saques/aportes.

Onde lancar as coisas no dia a dia:
  - saque da RF CDI   -> "RF_SAQUES" do ano em que aconteceu
  - aporte na RF      -> "RF_APORTES"
  - compra/venda de cotas num fundo aberto -> "movs" em "POSICOES_FIXAS"
"""

# ──────────────────────────────────────────────────────────────────────────────
# 2026 — ano encerrado. Mexa aqui so para corrigir algo do ano passado.
# ──────────────────────────────────────────────────────────────────────────────
ANO_2026 = {
    # Fundos da carteira. Nos fundos exclusivos voce e o unico cotista, entao a
    # quantidade de cotas e o patrimonio vem da propria CVM (PL / ESCALA).
    # Fundos abertos (com outros cotistas) ficam em POSICOES_FIXAS.
    "FUNDOS": [
        "63662461000140",   # Lagunna_78
        "63110432000175",   # Neblina_78
        "63105699000174",   # Neblina_Equity_78
        "07152165000128",   # EVEREST (incorporado ao Lagunna_78)
        "01608399000150",   # CSHG Top Acoes (fundo aberto — posicao fixa)
        "18307582000119",   # HFOF11 — Hedge Top FOFII 3 (FII, cotacao da B3)
    ],

    # ── FUNDOS ABERTOS: posicao propria em cotas ──────────────────────────────
    # Nesses fundos ha outros cotistas: o PL e o CAPTC/RESG_DIA da CVM sao do fundo
    # inteiro, nao seus. Por isso o patrimonio e  cotas x VL_QUOTA da CVM / ESCALA,
    # e so contam como aporte/resgate os movimentos listados aqui.
    #   "cotas"     -> quantidade em 31/12 do ano anterior (cotas cheias, como no extrato — o script divide pela ESCALA)
    #   "cota_base" -> valor da cota em 31/12 do ano anterior (usado se a CVM de dezembro falhar)
    #   "movs"      -> [("aaaa-mm-dd", +cotas aplicadas / -cotas resgatadas), ...]
    "POSICOES_FIXAS": {
        "01608399000150": {"cotas": 21851.93593, "cota_base": 69.4944466, "movs": []},
        # HFOF11: 441.115 cotas a R$ 6,63 em 31/12/2025 (~R$ 2.924,83 mil)
        "18307582000119": {"cotas": 441115, "cota_base": 6.63, "movs": [],
                           "conferir": {"2026-11-25": 5.38}},   # fechamentos conhecidos
    },

    # Movimentacoes que NAO sao entrada/saida de dinheiro seu, e sim transferencia
    # entre fundos da propria carteira (ex.: incorporacao). Continuam neutralizadas
    # no calculo de rentabilidade, mas nao entram no total de "Resgates".
    "FLUXOS_INTERNOS": [
        {"cnpj": "07152165000128", "de": "2026-03-16", "ate": "2026-03-20"},  # EVEREST -> Lagunna
        {"cnpj": "63662461000140", "de": "2026-03-16", "ate": "2026-03-20"},  # Lagunna <- EVEREST
    ],

    # O fundo incorporado sai da consolidacao no dia em que o destino absorve o
    # patrimonio dele. "data": None = auto-detecta pelo salto patrimonial.
    "INCORPORACOES": [
        {"origem": "07152165000128", "destino": "63662461000140", "data": None},
    ],

    # Grupos virtuais (consolidam varios fundos num card so)
    "GRUPOS": [
        ("Lagunna + EVEREST", "#00E5B0", ["63662461000140", "07152165000128"]),
        ("Neblina + Neblina Equity", "#FFD700", ["63110432000175", "63105699000174"]),
    ],

    # Saldo da RF (100% CDI) em 31/12/2025, ja dividido pela ESCALA
    "VALOR_RF_CDI": 17362.85,

    # Saques da RF CDI ao longo do ano — valores CHEIOS em R$ (o script divide pela
    # ESCALA). Saque em dia sem CDI (fim de semana/feriado) entra no proximo dia util.
    # O saque sai no inicio do dia, entao nao rende o CDI daquele dia. Saque com data
    # depois do ultimo dia com dados fica pendente e entra sozinho quando a data chegar.
    "RF_SAQUES": [
        ("2026-01-04",   200000.00),
        ("2026-01-09",   200000.00),
        ("2026-03-06",   200000.00),
        ("2026-03-09",   100000.00),
        ("2026-05-09",    40800.00),
        ("2026-05-12",    36000.00),
        ("2026-05-27",  1882940.13),
        ("2026-05-27",  1813029.32),
        ("2026-05-29",   200000.00),
        ("2026-06-03",    77710.00),
        ("2026-07-06",   124200.00),
        ("2026-07-06",    75800.00),
        ("2026-07-07",   200000.00),
        ("2026-07-08",   107000.00),
        ("2026-09-15",    32000.00),
        ("2026-09-17",      960.00),
        ("2026-09-25",    20000.00),
        ("2026-09-29",   330000.00),
        ("2026-09-30",    54000.00),
        ("2026-10-02",     8000.00),
        ("2026-10-05",   200000.00),
        ("2026-10-23",      600.00),
        ("2026-10-23",    13720.00),
        ("2026-10-27",     2160.00),
        ("2026-10-27",      320.00),
        ("2026-11-26",    54000.00),
    ],

    # Aportes na RF CDI (dinheiro novo que entrou) — valores CHEIOS em R$.
    # Mesmas regras dos saques: dia sem CDI vai pro proximo dia util; entra no
    # inicio do dia e ja rende o CDI daquele dia. Neutralizado na rentabilidade.
    # Opcional 3o campo: observacao que aparece na lista de movimentacoes.
    "RF_APORTES": [
    ],

    # Creditos que ja existiam em 31/12 do ano anterior (rendendo CDI), mas so foram
    # conhecidos/creditados na data indicada — valores CHEIOS em R$ na data do
    # credito. NAO sao aporte: o valor e descontado pelo CDI acumulado desde
    # 31/12 ate o dia util anterior ao credito e somado ao saldo inicial da RF.
    "RF_CREDITOS_PREEXISTENTES": [
        ("2026-07-08",  4582353.00, "Deposito judicial levantado"),
    ],

    # Taxa CDI anual por periodo — FALLBACK, so usada nas datas que nao vierem
    # do Banco Central (o normal e usar o CDI diario real do BCB).
    "CDI_PERIODOS": [
        {"de": "2026-01-01", "ate": "2026-03-18", "anual": 14.90},
        {"de": "2026-03-19", "ate": "2099-12-31", "anual": 14.65},
    ],
}

# ──────────────────────────────────────────────────────────────────────────────
# 2027 — ano corrente a partir de janeiro. Base: fechamento de 31/12/2026.
# ──────────────────────────────────────────────────────────────────────────────
ANO_2027 = {
    # EVEREST saiu: foi incorporado ao Lagunna_78 em 2026.
    "FUNDOS": [
        "63662461000140",   # Lagunna_78
        "63110432000175",   # Neblina_78
        "63105699000174",   # Neblina_Equity_78
        "01608399000150",   # CSHG Top Acoes (fundo aberto — posicao fixa)
        "18307582000119",   # HFOF11 — Hedge Top FOFII 3 (FII, cotacao da B3)
    ],

    # CONFIRA com o extrato de 31/12/2026. As quantidades abaixo sao as mesmas
    # de 2026 porque nao houve "movs" lancados no ano. A cota de 31/12/2026 vem
    # sozinha da CVM (CSHG) e da B3 (HFOF11), por isso "cota_base" fica vazio.
    "POSICOES_FIXAS": {
        "01608399000150": {"cotas": 21851.93593, "cota_base": None, "movs": []},
        "18307582000119": {"cotas": 441115, "cota_base": None, "movs": []},
    },

    "FLUXOS_INTERNOS": [],
    "INCORPORACOES": [],

    "GRUPOS": [
        ("Neblina + Neblina Equity", "#FFD700", ["63110432000175", "63105699000174"]),
    ],

    # None = usa o saldo final da RF CDI calculado no dashboard de 2026
    # (docs/2026/fechamento.json), assim 2027 comeca exatamente onde 2026 terminou.
    # Para usar o saldo do extrato, troque por um numero ja dividido pela ESCALA
    # (ex.: 12345.67 para R$ 12.345.670,00).
    "VALOR_RF_CDI": None,

    "RF_SAQUES": [
        # ("2027-01-15",   100000.00),
    ],
    "RF_APORTES": [
    ],
    "RF_CREDITOS_PREEXISTENTES": [
    ],

    # Fallback so se o BCB falhar. Atualize se a Selic mudar muito.
    "CDI_PERIODOS": [
        {"de": "2027-01-01", "ate": "2099-12-31", "anual": 14.65},
    ],
}

CONFIG = {
    2026: ANO_2026,
    2027: ANO_2027,
}
