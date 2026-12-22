"""
Gerador de Dashboard CVM (um ano por execucao)
Le o CSV consolidado gerado pelo coletar_cotas.py e gera um HTML
com graficos interativos de rentabilidade real dos fundos.

Uso: python gerar_dashboard.py [ANO]     (padrao: 2026)
As regras de cada ano (fundos, saques da RF, incorporacoes...) ficam em
config_anos.py. Saida: output/index.html e output/fechamento_<ANO>.json.
"""

import pandas as pd
import json
import os
import sys
from datetime import datetime, timezone, timedelta

# ──────────────────────────────────────────────────────────────────────────────
# CONFIGURACAO
# ──────────────────────────────────────────────────────────────────────────────

_BASE = os.getcwd()

from config_anos import CONFIG
ANO = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("ANO_DASHBOARD", "2026"))
if ANO not in CONFIG:
    print(f"ERRO: ano {ANO} sem bloco em config_anos.py"); sys.exit(1)
CFG = CONFIG[ANO]
DT_BASE  = f"{ANO-1}-12-31"          # rentabilidade parte do fechamento do ano anterior
MES_BASE = f"{ANO-1}12"              # informe da CVM de onde sai a cota base
_DT_BASE_BR = f"31/12/{ANO-1}"

CSV_PATH = os.path.join(_BASE, "output", f"cotas_fundos_{ANO}_consolidado.csv")

# Fundos da carteira e posicoes em fundos abertos: ver config_anos.py
FUNDOS = CFG["FUNDOS"]
POSICOES_FIXAS = CFG["POSICOES_FIXAS"]

# ── FIIs: cotacao de fechamento da B3 + rendimentos ───────────────────────────
# Nao existem no informe diario da CVM. coletar_cotas.py salva fechamento
# (COTAHIST da B3) e rendimentos (site da B3, por data-com) em docs/b3_cotacoes.csv.
# O rendimento entra no primeiro pregao DEPOIS da data-com (data-ex). A "cota" do dashboard e
# RETORNO TOTAL: fechamento + rendimentos por cota acumulados desde 31/12 do ano anterior.
# Assim o patrimonio (cotas x cota) inclui os rendimentos ja recebidos e a
# rentabilidade e comparavel aos fundos (que reinvestem internamente).
FUNDOS_B3 = {
    "18307582000119": "HFOF11",
}
B3_CACHE_PATH = os.path.join(_BASE, "docs", "b3_cotacoes.csv")
B3_INFO = {}   # cnpj -> base, serie {dt: (fechamento, rend_acum_por_cota)}, rendimentos

def cotas_posicao(cnpj_raw, dt):
    """Quantidade de cotas da sua posicao num fundo aberto na data."""
    p = POSICOES_FIXAS[cnpj_raw]
    return p["cotas"] + sum(q for d, q in p.get("movs", []) if d <= dt)

# ── ESCALA E FLUXOS ───────────────────────────────────────────────────────────
# Os valores da CVM sao em R$ cheios. Tudo no dashboard e dividido por ESCALA,
# apenas para nao expor os valores reais. Nenhum calculo depende disso: patrimonio,
# cotas, resgates e come-cotas sao todos escalados igualmente.
ESCALA = 1000.0

# Movimentacoes que NAO sao entrada/saida de dinheiro seu, e sim transferencia
# entre fundos da propria carteira (ex.: incorporacao). Continuam neutralizadas
# no calculo de rentabilidade, mas nao entram no total de "Resgates".
FLUXOS_INTERNOS = CFG["FLUXOS_INTERNOS"]

def eh_fluxo_interno(cnpj_raw, dt):
    for r in FLUXOS_INTERNOS:
        if r["cnpj"] == cnpj_raw and r["de"] <= dt <= r["ate"]:
            return True
    return False

# ── COME-COTAS ────────────────────────────────────────────────────────────────
# IR semestral que reduz a QUANTIDADE de cotas (nao o valor da cota), no ultimo
# dia util de maio e de novembro. Detectado pela queda na quantidade de cotas,
# entao funciona mesmo que a CVM nao reporte o evento em RESG_DIA.
COME_COTAS_FUNDOS = [
    "63110432000175",   # Neblina_78
]

# "neutro" -> tratado como resgate: sai da base de calculo, rentabilidade fica
#             BRUTA e comparavel ao CDI (que tambem e bruto no dashboard).
# "custo"  -> o IR reduz a rentabilidade, mostrando o resultado LIQUIDO.
COME_COTAS_TRATAMENTO = "neutro"

def eh_data_come_cotas(dt):
    """Ultimos dias uteis de maio ou novembro (janela folgada p/ feriados)."""
    try:
        mes, dia = int(dt[5:7]), int(dt[8:10])
    except Exception:
        return False
    return mes in (5, 11) and dia >= 25

CORES = {
    "63662461000140": "#1D9E75",
    "63110432000175": "#378ADD",
    "63105699000174": "#BA7517",
    "07152165000128": "#D85A30",
    "01608399000150": "#E8C547",
    "18307582000119": "#E05FA0",
    "cdi":            "#7F77DD",
}

NOMES_FUNDOS = {
    "63662461000140": "Lagunna_78",
    "63110432000175": "Neblina_78",
    "63105699000174": "Neblina_Equity_78",
    "07152165000128": "EVEREST",
    "01608399000150": "CSHG_Top_Acoes",
    "18307582000119": "HFOF11",
}

# RF CDI (saldo inicial, saques, aportes, creditos preexistentes): ver config_anos.py
VALOR_RF_CDI = CFG["VALOR_RF_CDI"]
if VALOR_RF_CDI is None:
    # Herda o saldo final calculado no dashboard do ano anterior
    _fech = os.path.join(_BASE, "docs", str(ANO-1), "fechamento.json")
    try:
        with open(_fech, encoding="utf-8") as _f:
            _fj = json.load(_f)
        VALOR_RF_CDI = float(_fj["rf_fim"])
        print(f"  RF CDI inicial herdado de {_fech}: R$ {VALOR_RF_CDI:,.2f} (saldo em {_fj.get('rf_dt_fim')})")
    except Exception as e:
        print(f"ERRO: VALOR_RF_CDI de {ANO} esta vazio e nao deu para ler {_fech} ({e}).")
        print("       Gere o dashboard de", ANO-1, "antes, ou informe o saldo em config_anos.py.")
        sys.exit(1)
RF_SAQUES = CFG["RF_SAQUES"]
RF_APORTES = CFG["RF_APORTES"]
RF_CREDITOS_PREEXISTENTES = CFG["RF_CREDITOS_PREEXISTENTES"]

# ── CDI diario real (BCB/SGS, serie 12) ───────────────────────────────────────
# coletar_cotas.py baixa esse cache; se ele existir, usamos a taxa REAL
# publicada pelo Banco Central em vez da aproximacao por taxa anual fixa mais
# abaixo. Se o cache nao existir ou faltar alguma data (fim de semana, feriado,
# API do BCB fora do ar no dia da coleta), cai automaticamente pro fallback —
# o dashboard nunca quebra por causa disso.
CDI_BCB_PATH = os.path.join(_BASE, "output", f"cdi_bcb_{ANO}.csv")
CDI_BCB = {}
if os.path.exists(CDI_BCB_PATH):
    try:
        _df_cdi = pd.read_csv(CDI_BCB_PATH, sep=";", encoding="utf-8-sig", dtype=str)
        for _, _row in _df_cdi.iterrows():
            try:
                CDI_BCB[_row["DT_COMPTC"]] = float(str(_row["TAXA_PCT"]).replace(",", ".")) / 100
            except Exception:
                continue
        print(f"  CDI real do BCB carregado: {len(CDI_BCB)} dias (cache: {CDI_BCB_PATH})")
    except Exception as e:
        print(f"  AVISO: nao foi possivel ler o cache de CDI do BCB ({e}). Usando taxa anual fixa.")
else:
    print("  Cache de CDI do BCB nao encontrado — usando taxa anual fixa (rode coletar_cotas.py pra gerar).")

# Taxa diária CDI por período (fórmula: (1 + taxa_anual)^(1/252) - 1)
# FALLBACK: só é usada para datas que não vieram no cache do BCB acima.
CDI_PERIODOS = CFG["CDI_PERIODOS"]

def taxa_diaria_cdi(dt):
    if dt in CDI_BCB:
        return CDI_BCB[dt]
    for p in CDI_PERIODOS:
        if p["de"] <= dt <= p["ate"]:
            return (1 + p["anual"] / 100) ** (1 / 252) - 1
    return 0.0

# ──────────────────────────────────────────────────────────────────────────────
# AUXILIARES
# ──────────────────────────────────────────────────────────────────────────────

def norm(s):
    return "".join(c for c in (s or "") if c.isdigit())

def fmt_cnpj(s):
    s = s.zfill(14)
    return f"{s[:2]}.{s[2:5]}.{s[5:8]}/{s[8:12]}-{s[12:]}"

# ──────────────────────────────────────────────────────────────────────────────
# LEITURA
# ──────────────────────────────────────────────────────────────────────────────

print(f"\n=== Gerador de Dashboard CVM {ANO} ===\n")

if not os.path.exists(CSV_PATH):
    print(f"ERRO: {CSV_PATH} nao encontrado.")
    print("Execute o cotas_cvm_app.py primeiro para gerar o CSV.")
    input("\nPressione Enter para fechar...")
    sys.exit(1)

print(f"Lendo: {CSV_PATH}")
df = pd.read_csv(CSV_PATH, sep=";", encoding="utf-8-sig", dtype=str)
print(f"  {len(df):,} registros | colunas: {list(df.columns)}\n")

# ── COTA BASE: último dia útil de dezembro do ano anterior ───────────────────────────────────
def baixar_cota_base(cnpjs_raw):
    url = f"https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/DADOS/inf_diario_fi_{MES_BASE}.zip"
    print(f"  Baixando cota base ({MES_BASE}) da CVM...")
    try:
        import requests as req, zipfile, io, csv
        r = req.get(url, timeout=120)
        print(f"  HTTP {r.status_code} — {len(r.content)//1024} KB")
        if r.status_code != 200:
            print(f"  AVISO: nao foi possivel baixar {MES_BASE}. Usando primeira cota de {ANO}.")
            return {}
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            csvname = next(n for n in z.namelist() if n.endswith(".csv"))
            with z.open(csvname) as f:
                reader = csv.DictReader(io.TextIOWrapper(f, encoding="latin-1"), delimiter=";")
                all_rows = list(reader)
        if not all_rows:
            print("  AVISO: arquivo vazio"); return {}
        col_cnpj = "CNPJ_FUNDO_CLASSE" if "CNPJ_FUNDO_CLASSE" in all_rows[0] else "CNPJ_FUNDO"
        print(f"  Coluna CNPJ: {col_cnpj}")
        print(f"  Exemplos de CNPJ no arquivo: {[norm(r.get(col_cnpj,'')) for r in all_rows[:5]]}")
        print(f"  CNPJs buscados: {list(cnpjs_raw)}")
        rows = [r for r in all_rows if norm(r.get(col_cnpj,"")) in cnpjs_raw]
        print(f"  {len(rows)} registros dos fundos em {MES_BASE}")
        ultima = {}
        for row in rows:
            c  = norm(row.get(col_cnpj,""))
            dt = row.get("DT_COMPTC","")
            if c not in ultima or dt > ultima[c]["dt"]:
                try: vl = float(row.get("VL_QUOTA","0").replace(",","."))
                except: vl = 0.0
                try: pl = float((row.get("VL_PATRIM_LIQ") or "0").replace(",","."))
                except: pl = 0.0
                ultima[c] = {"dt": dt, "cota": vl, "pl": pl}
        for c, v in ultima.items():
            print(f"    {fmt_cnpj(c)}: cota {v['cota']:.8f} | PL R$ {v['pl']:,.2f} em {v['dt']}")
        print()
        return ultima
    except Exception as e:
        print(f"  AVISO: {e}\n  Usando primeira cota de {ANO} como base.\n")
        return {}

cota_base_dez25 = baixar_cota_base(set(FUNDOS))

col = next((c for c in ["CNPJ_FUNDO","CNPJ_FUNDO_CLASSE"] if c in df.columns), df.columns[0])
df["CNPJ_NORM"] = df[col].apply(norm)
df["VL_QUOTA_F"] = pd.to_numeric(df["VL_QUOTA"].str.replace(",","."), errors="coerce")
df["DT_COMPTC"]  = df["DT_COMPTC"].str.strip()

# ── Colunas de patrimonio e movimentacao (nomes variam entre layouts da CVM) ──
def achar_col(*fragmentos):
    cols = [c.strip() for c in df.columns]
    for frag in fragmentos:
        for c in cols:
            if c.upper() == frag:
                return c
    for frag in fragmentos:
        for c in cols:
            if frag in c.upper():
                return c
    return None

def serie_num(nome_log, *fragmentos):
    c = achar_col(*fragmentos)
    if c is None:
        print(f"  AVISO: coluna {nome_log} nao encontrada no CSV — assumindo zero.")
        return pd.Series(0.0, index=df.index)
    print(f"  Coluna {nome_log}: {c}")
    return pd.to_numeric(
        df[c].astype(str).str.strip().str.replace(",", ".", regex=False),
        errors="coerce"
    ).fillna(0.0)

df["PL_F"]    = serie_num("patrimonio", "VL_PATRIM_LIQ", "PATRIM_LIQ")
df["CAPTC_F"] = serie_num("captacao",   "CAPTC_DIA", "CAPTC")
df["RESG_F"]  = serie_num("resgate",    "RESG_DIA", "RESG")

# Diagnostico: mostra o que foi realmente lido nas colunas de movimentacao
_soma_r = float(df["RESG_F"].sum()); _soma_c = float(df["CAPTC_F"].sum())
print(f"  Colunas disponiveis no CSV: {list(df.columns[:12])}")
print(f"  Soma bruta RESG_DIA no CSV: R$ {_soma_r:,.2f}  |  CAPTC_DIA: R$ {_soma_c:,.2f}")
if _soma_r == 0 and _soma_c == 0:
    print("  ATENCAO: nenhuma movimentacao encontrada no CSV. Ou nao houve resgate/aporte")
    print("           no periodo, ou a coluna nao veio no arquivo da CVM.")
print()

# ── Injeta os FIIs (B3) como se fossem linhas da CVM ──────────────────────────
def carregar_b3():
    if not FUNDOS_B3:
        return
    if not os.path.exists(B3_CACHE_PATH):
        print(f"  AVISO: {B3_CACHE_PATH} nao encontrado — FIIs ficam de fora (rode coletar_cotas.py)")
        return
    cache = pd.read_csv(B3_CACHE_PATH, sep=";", encoding="utf-8-sig", dtype=str)
    dts_cvm = sorted(df.dropna(subset=["VL_QUOTA_F"])["DT_COMPTC"].unique())
    if not dts_cvm:
        return
    dt_max = dts_cvm[-1]
    novas = []
    for cnpj_raw, tk in FUNDOS_B3.items():
        c = cache[cache["TICKER"] == tk].sort_values("DATA")
        fech = {r["DATA"]: float(r["FECHAMENTO"]) for _, r in c.iterrows() if str(r["FECHAMENTO"]) not in ("", "nan")}
        divs = {r["DATA"]: float(r["DIVIDENDO"] or 0) for _, r in c.iterrows() if float(r["DIVIDENDO"] or 0) > 0}   # chave = data-com
        base_dts = [d for d in fech if d <= DT_BASE]
        if not base_dts:
            print(f"  AVISO: {tk} sem fechamento de {ANO-1} no cache — fica de fora"); continue
        cota_b = fech[max(base_dts)]
        cota_base_dez25[cnpj_raw] = {"dt": max(base_dts), "cota": cota_b, "pl": 0.0}
        print(f"  {tk}: base {max(base_dts)} fechamento R$ {cota_b:.4f}")
        # Confere a fonte contra os fechamentos que voce informou (1% de folga).
        # Diferenca grande = desdobramento/grupamento ajustado pela fonte ou dado errado.
        _pos = POSICOES_FIXAS.get(cnpj_raw, {})
        _chk = dict(_pos.get("conferir", {}))
        if _pos.get("cota_base"):
            _chk[max(base_dts)] = _pos["cota_base"]
        for _d, _v in sorted(_chk.items()):
            if _d not in fech:
                continue
            _ok = abs(fech[_d] / _v - 1) <= 0.01
            print(f"  {tk}: conferencia {_d}  fonte R$ {fech[_d]:.4f}  x  informado R$ {_v:.4f}  "
                  + ("[OK]" if _ok else "[ATENCAO: diferenca acima de 1%]"))
        div_ac = 0.0; ult = None; n_ff = 0
        # pregoes da B3 + datas da CVM (ff do ultimo fechamento se faltar pregao)
        for d in sorted(set(d for d in fech if DT_BASE < d <= dt_max) | set(dts_cvm)):
            if d in fech:
                ult_f = fech[d]
            elif ult is None:
                continue
            else:
                n_ff += 1
            div_ac += sum(v for k, v in divs.items() if (ult or max(base_dts)) <= k < d)   # data-ex
            ult = d
            B3_INFO.setdefault(cnpj_raw, {"tk": tk, "dt_base": max(base_dts), "fech_ini": cota_b,
                                          "serie": {}, "divs": sorted((k, v) for k, v in divs.items()
                                                                      if k >= max(base_dts))})
            B3_INFO[cnpj_raw]["serie"][d] = (ult_f, div_ac)
            novas.append({"CNPJ_NORM": cnpj_raw, "DT_COMPTC": d,
                          "VL_QUOTA_F": round(ult_f + div_ac, 8),
                          "PL_F": 0.0, "CAPTC_F": 0.0, "RESG_F": 0.0})
        print(f"  {tk}: {len(novas)} dias  |  rendimentos no ano R$ {div_ac:.4f}/cota"
              + (f"  |  {n_ff} dia(s) sem pregao no cache (repetiu o ultimo fechamento)" if n_ff else ""))
    if novas:
        return pd.DataFrame(novas)

_b3 = carregar_b3()
if _b3 is not None:
    df = pd.concat([df, _b3], ignore_index=True)

df = df.dropna(subset=["VL_QUOTA_F","DT_COMPTC"]).sort_values("DT_COMPTC")

datas_todas = sorted(df["DT_COMPTC"].unique())

# Fator CDI diário por data
fator_cdi = {dt: taxa_diaria_cdi(dt) for dt in datas_todas}

cdi_idx = {}; acum = 1.0
for dt in datas_todas:
    acum *= (1+fator_cdi[dt]); cdi_idx[dt] = acum

# ──────────────────────────────────────────────────────────────────────────────
# PROCESSA FUNDOS
# ──────────────────────────────────────────────────────────────────────────────

fundos = []

for cnpj_raw in FUNDOS:
    df_f = df[df["CNPJ_NORM"]==cnpj_raw].drop_duplicates("DT_COMPTC").sort_values("DT_COMPTC")
    if df_f.empty:
        print(f"  SEM DADOS: {fmt_cnpj(cnpj_raw)}"); continue

    nome = NOMES_FUNDOS.get(cnpj_raw, fmt_cnpj(cnpj_raw))
    cota_map = dict(zip(df_f["DT_COMPTC"], df_f["VL_QUOTA_F"]))
    pl_map   = dict(zip(df_f["DT_COMPTC"], df_f["PL_F"]))
    capt_map = dict(zip(df_f["DT_COMPTC"], df_f["CAPTC_F"]))
    resg_map = dict(zip(df_f["DT_COMPTC"], df_f["RESG_F"]))
    dt_ini   = df_f["DT_COMPTC"].iloc[0]

    fixo = cnpj_raw in POSICOES_FIXAS
    if fixo:
        _n = df_f.shape[0]; _nd = df[df["CNPJ_NORM"]==cnpj_raw]["DT_COMPTC"].shape[0]
        if _nd > _n:
            print(f"  ATENCAO: {nome} tem mais de uma linha por data na CVM (subclasses?) — usando a primeira")
    if cnpj_raw in cota_base_dez25 and cota_base_dez25[cnpj_raw]["cota"] > 0:
        cota_ini = cota_base_dez25[cnpj_raw]["cota"]
        print(f"  Base: cota de {MES_BASE} = {cota_ini:.8f}")
        if fixo:
            _cb = POSICOES_FIXAS[cnpj_raw].get("cota_base")
            if _cb and abs(cota_ini / _cb - 1) > 0.001:
                print(f"  ATENCAO: cota da CVM em {MES_BASE} ({cota_ini:.7f}) difere da informada ({_cb:.7f})")
    elif fixo and POSICOES_FIXAS[cnpj_raw].get("cota_base"):
        cota_ini = POSICOES_FIXAS[cnpj_raw]["cota_base"]
        print(f"  Base: cota informada em {_DT_BASE_BR} = {cota_ini:.8f}")
    else:
        cota_ini = cota_map[dt_ini]
        print(f"  Base: primeira cota de {ANO} = {cota_ini:.8f}")

    def patrim_em(dt):
        """Patrimonio na escala do dashboard: PL publicado pela CVM / ESCALA.
        Fundo aberto: suas cotas x cota do dia / ESCALA."""
        if fixo:
            return cotas_posicao(cnpj_raw, dt) * (cota_map.get(dt, 0.0) or 0.0) / ESCALA
        return (pl_map.get(dt, 0.0) or 0.0) / ESCALA

    hist = []
    # acumulados: *_tot inclui transferencias internas; *_ext so dinheiro seu
    resg_tot = capt_tot = resg_ext_ac = capt_ext_ac = cc_tot = qt_cc_tot = qt_flx_tot = 0.0

    pat0 = qt_dez = 0.0
    if fixo:
        qt_dez = round(POSICOES_FIXAS[cnpj_raw]["cotas"] / ESCALA, 6)
        pat0   = round(POSICOES_FIXAS[cnpj_raw]["cotas"] * cota_ini / ESCALA, 2)
    elif cnpj_raw in cota_base_dez25:
        base   = cota_base_dez25[cnpj_raw]
        pat0   = round((base.get("pl", 0.0) or 0.0) / ESCALA, 2)
        qt_dez = round(pat0 / cota_ini, 6) if cota_ini else 0.0
    if pat0 > 0:
        hist.append({
            "dt": DT_BASE,
            "cota": round(cota_ini, 8),
            "cotas_qt": qt_dez,
            "patrimonio": pat0,
            "rent_acum": 0.0,
            "var_diaria": 0.0,
            "capt": 0.0, "resg": 0.0, "capt_ext": 0.0, "resg_ext": 0.0, "cc": 0.0,
            "resg_acum": 0.0, "capt_acum": 0.0,
        })

    for dt in datas_todas:
        if dt not in cota_map: continue
        c   = cota_map[dt]
        pat = round(patrim_em(dt), 2)
        if pat <= 0: continue        # fundo sem patrimonio publicado nessa data
        if fixo and pl_map.get(dt, 0.0) and cotas_posicao(cnpj_raw, dt) * c > pl_map[dt] * 1.0001 \
                and not hist[-1:] == [] and not getattr(patrim_em, "_avisou", False):
            print(f"  ATENCAO: sua posicao em {nome} (R$ {cotas_posicao(cnpj_raw, dt)*c:,.2f}) "
                  f"e maior que o PL do fundo em {dt} (R$ {pl_map[dt]:,.2f}) — confira a qtd de cotas")
            patrim_em._avisou = True
        qt  = round(pat / c, 6) if c else 0.0   # 6 casas: evita erro de centavos no come-cotas

        if fixo:
            # So os seus movimentos (POSICOES_FIXAS["movs"]), valorizados na cota do dia
            _mq = sum(q for d, q in POSICOES_FIXAS[cnpj_raw].get("movs", [])
                      if d <= dt and (not hist or d > hist[-1]["dt"]))
            capt = round(max(_mq, 0.0) * c / ESCALA, 2)
            resg = round(max(-_mq, 0.0) * c / ESCALA, 2)
        else:
            capt = round(capt_map.get(dt, 0.0) / ESCALA, 2)
            resg = round(resg_map.get(dt, 0.0) / ESCALA, 2)

        # Come-cotas: queda na quantidade de cotas sem mudanca no valor da cota.
        # A CVM nao reporta esse evento em RESG_DIA, entao o come-cotas e a parte
        # da queda de cotas que NAO esta explicada por um resgate declarado.
        cc = 0.0
        if cnpj_raw in COME_COTAS_FUNDOS and eh_data_come_cotas(dt) and hist:
            qt_ant = hist[-1]["cotas_qt"]
            # Exige queda material (>0,01% das cotas): abaixo disso e so ruido
            # de arredondamento no PL publicado, nao imposto.
            if qt_ant > 0 and (qt_ant - qt) / qt_ant > 0.0001:
                queda = round((qt_ant - qt) * c, 2)
                cc = round(max(0.0, queda - resg), 2)
                if cc > 0:
                    cc_tot += cc
                    qt_cc_tot += (cc / c) if c else 0.0
                    print(f"      Come-cotas em {dt}: R$ {cc:,.2f}  "
                          f"({qt_ant:,.3f} -> {qt:,.3f} cotas)"
                          + (f"  [resgate declarado no mesmo dia: R$ {resg:,.2f}]" if resg else ""))

        interno  = eh_fluxo_interno(cnpj_raw, dt)
        capt_ext = 0.0 if interno else capt
        resg_ext = 0.0 if interno else resg

        capt_tot    += capt;     resg_tot    += resg
        capt_ext_ac += capt_ext; resg_ext_ac += resg_ext
        if c: qt_flx_tot += (capt - resg) / c   # cotas criadas/consumidas por fluxo

        ra = round((c/cota_ini-1)*100, 6) if cota_ini else 0.0
        if hist and hist[-1]["cota"] and hist[-1]["cota"] != 0:
            vd = round((c/hist[-1]["cota"]-1)*100, 6)
        else:
            vd = 0.0
        hist.append({
            "dt": dt, "cota": round(c,8), "cotas_qt": qt, "patrimonio": pat,
            "rent_acum": ra, "var_diaria": vd,
            "capt": capt, "resg": resg, "capt_ext": capt_ext, "resg_ext": resg_ext,
            "cc": cc,
            "resg_acum": round(resg_ext_ac, 2), "capt_acum": round(capt_ext_ac, 2),
        })

    if not hist: continue

    dt_fim      = hist[-1]["dt"]
    dt_ini_exib = hist[0]["dt"]
    cota_fim    = hist[-1]["cota"]
    rent_final  = round((cota_fim/cota_ini-1)*100, 6) if cota_ini else 0.0
    patrim_ini  = hist[0]["patrimonio"]
    patrim_fim  = hist[-1]["patrimonio"]
    # Resultado do fundo: neutraliza todo capital que entrou/saiu, inclusive
    # a incorporacao (do ponto de vista do fundo, ela e capital novo).
    # O come-cotas so volta para a conta no modo "neutro" (rentabilidade bruta).
    cc_ajuste   = cc_tot if COME_COTAS_TRATAMENTO == "neutro" else 0.0
    ganho       = round(patrim_fim + resg_tot + cc_ajuste - capt_tot - patrim_ini, 2)

    fundos.append({
        "cnpj": fmt_cnpj(cnpj_raw), "cnpj_raw": cnpj_raw,
        "nome": nome, "nome_curto": NOMES_FUNDOS.get(cnpj_raw, cnpj_raw[:6]),
        "color": CORES.get(cnpj_raw,"#aaa"),
        "cota_ini": cota_ini, "cota_fim": cota_fim,
        "rent": rent_final, "patrim_ini": patrim_ini, "patrim_fim": patrim_fim,
        "ganho": ganho, "dt_ini": dt_ini_exib, "dt_fim": dt_fim,
        "n_dias": len(hist), "historico": hist,
        "resg_total": round(resg_ext_ac, 2), "capt_total": round(capt_ext_ac, 2),
        "resg_bruto": round(resg_tot, 2),   "capt_bruto": round(capt_tot, 2),
        "cc_total": round(cc_tot, 2),
        "incorporado": "", "encerrado": False,
    })

    if cnpj_raw in B3_INFO and dt_fim in B3_INFO[cnpj_raw]["serie"]:
        # Abre o retorno do FII: variacao da cotacao x rendimentos distribuidos
        _bi = B3_INFO[cnpj_raw]; _serie = _bi["serie"]; _dts_s = sorted(_serie)
        _f_fim, _div_ac = _serie[dt_fim]
        _rend = []
        for _dc, _v in _bi["divs"]:
            _ex = next((x for x in _dts_s if x > _dc), None)   # data-ex = 1o pregao apos a data-com
            if _ex is None or _ex > dt_fim:
                continue
            _q = cotas_posicao(cnpj_raw, _ex)
            _rend.append({"data_com": _dc, "data_ex": _ex, "por_cota": round(_v, 8),
                          "valor": round(_q * _v / ESCALA, 2)})
        _rend_rs = round(sum(r["valor"] for r in _rend), 2)
        fundos[-1]["b3"] = {
            "ticker": _bi["tk"], "dt_base": _bi["dt_base"],
            "fech_ini": round(_bi["fech_ini"], 4), "fech_fim": round(_f_fim, 4),
            "rent_preco": round((_f_fim / _bi["fech_ini"] - 1) * 100, 6) if _bi["fech_ini"] else 0.0,
            "rent_div":   round(_div_ac / _bi["fech_ini"] * 100, 6) if _bi["fech_ini"] else 0.0,
            "rend_por_cota": round(_div_ac, 8),
            "rend_rs": _rend_rs,
            "valoriz_rs": round(ganho - _rend_rs, 2),     # fecha com o Resultado
            "rendimentos": _rend,
        }
        _b = fundos[-1]["b3"]
        print(f"      Cotacao {_b['fech_ini']:.2f} -> {_b['fech_fim']:.2f}: {_b['rent_preco']:+.4f}% (R$ {_b['valoriz_rs']:+,.2f})"
              f"  |  Rendimentos R$ {_b['rend_por_cota']:.4f}/cota: {_b['rent_div']:+.4f}% (R$ {_b['rend_rs']:+,.2f}, {len(_rend)} pagamentos)")
    print(f"  OK  {fmt_cnpj(cnpj_raw)}  {nome[:40]}")
    print(f"      Rent: {rent_final:+.4f}%  |  Patrim: R$ {patrim_ini:,.2f} -> R$ {patrim_fim:,.2f}  |  Resultado: R$ {ganho:+,.2f}")
    if resg_ext_ac or capt_ext_ac:
        print(f"      Resgates: R$ {resg_ext_ac:,.2f}  |  Aportes: R$ {capt_ext_ac:,.2f}")
    # Reconciliacao: a variacao das cotas no periodo deve ser explicada
    # integralmente por come-cotas e por aportes/resgates.
    qt_ini_f  = hist[0]["cotas_qt"]
    qt_fim_f  = hist[-1]["cotas_qt"]
    qt_expl   = qt_flx_tot - qt_cc_tot
    residuo   = (qt_fim_f - qt_ini_f) - qt_expl
    flag = "OK" if abs(residuo) <= max(0.001, abs(qt_ini_f) * 0.0002) else "ATENCAO"
    partes = []
    if qt_cc_tot:               partes.append(f"come-cotas -{qt_cc_tot:,.3f}")
    if abs(qt_flx_tot) > 0.001: partes.append(f"fluxo {qt_flx_tot:+,.3f}")
    det = ("  (" + " | ".join(partes) + ")") if partes else ""
    print(f"      [{flag}] Cotas {qt_ini_f:,.3f} -> {qt_fim_f:,.3f}  "
          f"residuo {residuo:+,.3f}{det}")
    print()

if not fundos:
    print("ERRO: nenhum fundo processado.")
    input("\nPressione Enter para fechar..."); sys.exit(1)

# ── INCORPORACOES: detecta a data real do salto patrimonial ───────────────────
# O fundo incorporado precisa sair da consolidacao exatamente no dia em que o
# fundo destino absorve o patrimonio dele. Se sair um dia depois, o dinheiro e
# contado duas vezes e o grafico do grupo dispara. "data": None = auto-detecta.
INCORPORACOES = CFG["INCORPORACOES"]

ATIVO_ATE = {}   # cnpj -> ultima data em que o fundo entra na consolidacao

def _get(cnpj_raw):
    return next((f for f in fundos if f["cnpj_raw"] == cnpj_raw), None)

for inc in INCORPORACOES:
    fo, fd = _get(inc["origem"]), _get(inc["destino"])
    if not fo or not fd:
        continue
    data = inc.get("data")
    if not data:
        for i in range(1, len(fd["historico"])):
            a, b = fd["historico"][i-1], fd["historico"][i]
            if not a["cota"] or not a["patrimonio"]:
                continue
            esperado = a["patrimonio"] * (b["cota"] / a["cota"])
            salto    = b["patrimonio"] - esperado
            ev = next((x for x in reversed(fo["historico"]) if x["dt"] <= a["dt"]), None)
            if ev and ev["patrimonio"] > 0 and salto > 0.5 * ev["patrimonio"]:
                data = b["dt"]
                print(f"  Incorporacao detectada: {NOMES_FUNDOS.get(inc['origem'],'')} -> "
                      f"{NOMES_FUNDOS.get(inc['destino'],'')} em {data}")
                print(f"    Salto em {NOMES_FUNDOS.get(inc['destino'],'')}: R$ {salto:,.2f}  |  "
                      f"Patrimonio do incorporado em {ev['dt']}: R$ {ev['patrimonio']:,.2f}")
                break
    if not data:
        print(f"  ATENCAO: incorporacao nao detectada para {fmt_cnpj(inc['origem'])}.")
        print(f"           Informe a data manualmente em INCORPORACOES para evitar dupla contagem.\n")
        continue

    # Origem so vale ate o dia anterior ao salto
    antes = [h for h in fo["historico"] if h["dt"] < data]
    if not antes:
        continue
    ATIVO_ATE[inc["origem"]] = antes[-1]["dt"]
    fo["historico"]  = antes
    fo["dt_fim"]     = antes[-1]["dt"]
    fo["cota_fim"]   = antes[-1]["cota"]
    fo["patrim_fim"] = antes[-1]["patrimonio"]
    fo["n_dias"]     = len(antes)
    fo["rent"]       = round((fo["cota_fim"]/fo["cota_ini"]-1)*100, 6) if fo["cota_ini"] else 0.0
    fo["resg_total"] = round(sum(h.get("resg_ext",0.0) for h in antes), 2)
    fo["capt_total"] = round(sum(h.get("capt_ext",0.0) for h in antes), 2)
    fo["resg_bruto"] = round(sum(h.get("resg",0.0) for h in antes), 2)
    fo["capt_bruto"] = round(sum(h.get("capt",0.0) for h in antes), 2)
    fo["ganho"]      = round(fo["patrim_fim"] + fo["resg_bruto"] - fo["capt_bruto"] - fo["patrim_ini"], 2)
    fo["encerrado"] = True
    d = antes[-1]["dt"]
    fo["incorporado"] = (f"Incorporado ao {NOMES_FUNDOS.get(inc['destino'], fmt_cnpj(inc['destino']))}"
                         f" em {d[8:10]}/{d[5:7]}/{d[0:4]}")
    print(f"    {NOMES_FUNDOS.get(inc['origem'],'')} encerrado na consolidacao em {d}\n")

def ativo_em(cnpj_raw, dt):
    """O fundo entra na consolidacao nesta data?"""
    limite = ATIVO_ATE.get(cnpj_raw)
    return limite is None or dt <= limite

# ── RF CDI ────────────────────────────────────────────────────────────────────
dt_base = DT_BASE

# Cota sintetica (comeca em 1.0 e acompanha o indice acumulado do CDI) — usada
# so para o card individual da RF ter os mesmos campos (Cota inicial/atual,
# Cotas) dos cards dos fundos reais. Nao muda patrimonio/rent_acum/var_diaria,
# que continuam alimentando o total da carteira exatamente como antes.
RF_COTA_INI = 1.0

# Creditos preexistentes -> valor em 31/12 do ano anterior = valor no credito / CDI acumulado
# ate o dia util anterior (o credito entra no inicio do dia, entao o valor
# informado ja inclui o CDI ate a vespera). Somado ao saldo inicial da RF.
VALOR_RF_CDI_INFORMADO = VALOR_RF_CDI
for _cr in RF_CREDITOS_PREEXISTENTES:
    _d, _v = _cr[0], _cr[1] / ESCALA
    _alvo = next((x for x in datas_todas if x >= _d and x > dt_base), None)
    if _alvo is None:
        print(f"  ATENCAO: credito preexistente de {_d} depois do ultimo dia com dados — "
              f"descontado so ate {datas_todas[-1]}")
        _ant = [x for x in datas_todas if x > dt_base]
    else:
        _ant = [x for x in datas_todas if dt_base < x < _alvo]
    _fat = cdi_idx[_ant[-1]] if _ant else 1.0
    _v0 = _v / _fat
    VALOR_RF_CDI += _v0
    print(f"  RF CDI: credito preexistente {_d} R$ {_v:,.2f} / CDI acum. {(_fat-1)*100:.4f}% "
          f"({_DT_BASE_BR} a {_ant[-1] if _ant else dt_base}) = R$ {_v0:,.2f} em {_DT_BASE_BR}"
          + (f"  [{_cr[2]}]" if len(_cr) > 2 and _cr[2] else ""))
if RF_CREDITOS_PREEXISTENTES:
    print(f"  RF CDI: saldo inicial R$ {VALOR_RF_CDI_INFORMADO:,.2f} + creditos = R$ {VALOR_RF_CDI:,.2f}")

# Saques -> dia util do dashboard em que entram (primeira data >= data do saque)
rf_saque_dia = {}
rf_saques_pend = []
for _d, _v in RF_SAQUES:
    _alvo = next((x for x in datas_todas if x >= _d and x > dt_base), None)
    if _alvo is None:
        rf_saques_pend.append((_d, _v / ESCALA)); continue
    rf_saque_dia[_alvo] = rf_saque_dia.get(_alvo, 0.0) + _v / ESCALA

rf_aporte_dia = {}; rf_aporte_obs = {}
for _ap in RF_APORTES:
    _d, _v = _ap[0], _ap[1]
    _alvo = next((x for x in datas_todas if x >= _d and x > dt_base), None)
    if _alvo is None:
        rf_saques_pend.append((_d, -_v / ESCALA)); continue
    rf_aporte_dia[_alvo] = rf_aporte_dia.get(_alvo, 0.0) + _v / ESCALA
    if len(_ap) > 2 and _ap[2]:
        rf_aporte_obs[_alvo] = _ap[2]

rf_hist  = [{"dt": dt_base, "cota": round(RF_COTA_INI, 8), "cotas_qt": round(VALOR_RF_CDI, 6),
             "patrimonio": round(VALOR_RF_CDI, 2), "rent_acum": 0.0, "var_diaria": 0.0,
             "resg": 0.0, "resg_acum": 0.0, "capt": 0.0, "capt_acum": 0.0}]
rf_pat = {dt_base: VALOR_RF_CDI}
_p = VALOR_RF_CDI; _idx_ant = 1.0; _resg_ac = 0.0; _capt_ac = 0.0
for dt in datas_todas:
    if dt <= dt_base: continue
    _s = rf_saque_dia.get(dt, 0.0)
    _a = rf_aporte_dia.get(dt, 0.0)
    _resg_ac += _s; _capt_ac += _a
    _p = (_p - _s + _a) * (cdi_idx[dt] / _idx_ant)   # fluxo no inicio do dia, depois rende o CDI
    _idx_ant = cdi_idx[dt]
    if _p < -0.005:
        print(f"  ATENCAO: saldo da RF CDI ficou negativo em {dt} (R$ {_p:,.2f}) — confira os saques")
    rf_pat[dt] = _p
    rf_hist.append({
        "dt": dt,
        "cota": round(cdi_idx[dt], 8),
        "cotas_qt": round(_p / cdi_idx[dt], 6),
        "patrimonio": round(_p, 2),
        "rent_acum":  round((cdi_idx[dt]-1)*100, 6),
        "var_diaria": round(fator_cdi[dt]*100, 6),
        "resg": round(_s, 2), "resg_acum": round(_resg_ac, 2),
        "capt": round(_a, 2), "capt_acum": round(_capt_ac, 2),
    })

def rf_pat_em(dt):
    """Patrimonio da RF na data (ou no ultimo dia util anterior)."""
    if dt in rf_pat: return rf_pat[dt]
    ant = [x for x in rf_pat if x <= dt]
    return rf_pat[max(ant)] if ant else VALOR_RF_CDI

rf_ini  = VALOR_RF_CDI
rf_fim  = rf_hist[-1]["patrimonio"] if rf_hist else rf_ini
rf_rent = rf_hist[-1]["rent_acum"]  if rf_hist else 0.0
rf_resg = rf_hist[-1]["resg_acum"]  if rf_hist else 0.0
rf_capt = rf_hist[-1]["capt_acum"]  if rf_hist else 0.0
# Resultado = o que sobrou + o que foi sacado - o que entrou de novo - o inicial
rf_ganho= round(rf_fim + rf_resg - rf_capt - rf_ini, 2)
if rf_saques_pend:
    print(f"  RF CDI: {len(rf_saques_pend)} movimento(s) com data depois do ultimo dia com dados (pendentes; negativo = aporte): "
          + ", ".join(f"{d} R$ {v:,.2f}" for d, v in rf_saques_pend))
print(f"  RF CDI  R$ {rf_ini:,.2f} -> R$ {rf_fim:,.2f}  |  Saques R$ {rf_resg:,.2f}  |  Aportes R$ {rf_capt:,.2f}  |  Rent: {rf_rent:+.4f}%  |  Resultado: R$ {rf_ganho:+,.2f}\n")

# ── FLUXOS EXTERNOS POR DATA (aportes/resgates seus) ──────────────────────────
fluxo_dia = {}
resgates_lista = []
for f in fundos:
    for h in f["historico"]:
        d = fluxo_dia.setdefault(h["dt"], {"capt": 0.0, "resg": 0.0, "cc": 0.0})
        d["capt"] += h.get("capt_ext", 0.0)
        d["resg"] += h.get("resg_ext", 0.0)
        d["cc"]   += h.get("cc", 0.0)
        if h.get("cc", 0.0) > 0:
            resgates_lista.append({"dt": h["dt"], "fundo": f["nome_curto"], "color": f["color"],
                                   "valor": h["cc"], "tipo": "come-cotas", "imposto": True})
        if h.get("resg_ext", 0.0) > 0:
            resgates_lista.append({"dt": h["dt"], "fundo": f["nome_curto"],
                                   "color": f["color"], "valor": h["resg_ext"], "tipo": "resgate"})
        if h.get("capt_ext", 0.0) > 0:
            resgates_lista.append({"dt": h["dt"], "fundo": f["nome_curto"],
                                   "color": f["color"], "valor": h["capt_ext"], "tipo": "aporte"})
        # transferencias internas (incorporacao): aparecem na lista, mas nao somam
        r_int = round(h.get("resg", 0.0) - h.get("resg_ext", 0.0), 2)
        c_int = round(h.get("capt", 0.0) - h.get("capt_ext", 0.0), 2)
        if r_int > 0:
            resgates_lista.append({"dt": h["dt"], "fundo": f["nome_curto"], "color": f["color"],
                                   "valor": r_int, "tipo": "incorporacao", "interno": True, "sinal": -1})
        if c_int > 0:
            resgates_lista.append({"dt": h["dt"], "fundo": f["nome_curto"], "color": f["color"],
                                   "valor": c_int, "tipo": "incorporacao", "interno": True, "sinal": 1})
for _dt, _h in ((h["dt"], h) for h in rf_hist):
    if _h.get("resg", 0.0) > 0:
        d = fluxo_dia.setdefault(_dt, {"capt": 0.0, "resg": 0.0, "cc": 0.0})
        d["resg"] += _h["resg"]
        resgates_lista.append({"dt": _dt, "fundo": "RF CDI", "color": CORES["cdi"],
                               "valor": _h["resg"], "tipo": "resgate"})
    if _h.get("capt", 0.0) > 0:
        d = fluxo_dia.setdefault(_dt, {"capt": 0.0, "resg": 0.0, "cc": 0.0})
        d["capt"] += _h["capt"]
        _obs = rf_aporte_obs.get(_dt)
        resgates_lista.append({"dt": _dt, "fundo": "RF CDI" + (f" \u00b7 {_obs}" if _obs else ""),
                               "color": CORES["cdi"], "valor": _h["capt"], "tipo": "aporte"})
resgates_lista.sort(key=lambda x: (x["dt"], x["fundo"]))

resg_geral = round(sum(f["resg_total"] for f in fundos) + rf_resg, 2)
capt_geral = round(sum(f["capt_total"] for f in fundos) + rf_capt, 2)
cc_geral   = round(sum(f.get("cc_total", 0.0) for f in fundos), 2)
if cc_geral:
    modo = "neutro (rentabilidade bruta)" if COME_COTAS_TRATAMENTO == "neutro" else "custo (rentabilidade liquida)"
    print(f"  COME-COTAS: R$ {cc_geral:,.2f} no periodo  |  tratamento: {modo}")
if resgates_lista:
    print(f"  MOVIMENTACOES: {len(resgates_lista)} evento(s)  |  Resgates R$ {resg_geral:,.2f}  |  Aportes R$ {capt_geral:,.2f}")
    for m in resgates_lista:
        print(f"    {m['dt']}  {m['tipo']:8s} {m['fundo']:20s} R$ {m['valor']:>12,.2f}")
    print()
else:
    print("  MOVIMENTACOES: nenhum aporte ou resgate externo no periodo.\n")

# ── TOTAIS ────────────────────────────────────────────────────────────────────
tot_ini   = sum(f["patrim_ini"] for f in fundos) + rf_ini
tot_fim   = sum(f["patrim_fim"] for f in fundos) + rf_fim
tot_ganho = round(tot_fim-tot_ini, 2)
tot_rent  = round((tot_fim/tot_ini-1)*100, 6) if tot_ini else 0
_ativos   = [f for f in fundos if not f.get("encerrado")]
ultima_dt = min(f["dt_fim"] for f in _ativos) if _ativos else max(f["dt_fim"] for f in fundos)

print(f"  TOTAL  R$ {tot_ini:,.2f} -> R$ {tot_fim:,.2f}  |  {tot_rent:+.4f}%  |  R$ {tot_ganho:+,.2f}\n")

# ── DEFASAGEM DE PUBLICACAO ───────────────────────────────────────────────────
# A consolidacao corta na MENOR data final entre os fundos ativos: se um
# administrador ainda nao entregou o informe, o total nao pode ser calculado
# sem inventar dado. Aqui so identificamos quem esta atrasado, para avisar na
# tela em vez de deixar o painel "parado" sem explicacao.
dt_disponivel = max(f["dt_fim"] for f in _ativos) if _ativos else ultima_dt
pendentes = sorted(
    [f for f in _ativos if f["dt_fim"] < dt_disponivel],
    key=lambda f: (f["dt_fim"], f["nome_curto"])
)

if pendentes:
    print(f"  DEFASAGEM: dado mais recente na CVM e {dt_disponivel}, "
          f"consolidado cortado em {ultima_dt}")
    for f in pendentes:
        print(f"    aguardando {f['nome_curto']:20s} — ultimo informe em {f['dt_fim']}")
    print()
else:
    print(f"  DEFASAGEM: nenhuma — todos os fundos ativos publicados ate {ultima_dt}\n")

# ── VERIFICAÇÃO DA INCORPORAÇÃO EVEREST → LAGUNNA ────────────────────────────
cnpj_lagunna  = "63662461000140"
cnpj_everest  = "07152165000128"
f_lagunna = next((f for f in fundos if f["cnpj_raw"] == cnpj_lagunna), None)
f_everest = next((f for f in fundos if f["cnpj_raw"] == cnpj_everest), None)

if f_lagunna and f_everest:
    print("  === Verificação Incorporação EVEREST → Lagunna_78 ===")
    dt_corte = ATIVO_ATE.get(cnpj_everest, "2026-03-17")
    h_ev_17 = next((h for h in reversed(f_everest["historico"]) if h["dt"] <= dt_corte), None)
    h_la_17 = next((h for h in reversed(f_lagunna["historico"]) if h["dt"] <= dt_corte), None)
    h_la_18 = next((h for h in f_lagunna["historico"] if h["dt"] > dt_corte), None)

    if h_ev_17 and h_la_17 and h_la_18:
        tot_antes = h_la_17["patrimonio"] + h_ev_17["patrimonio"]
        tot_depois = h_la_18["patrimonio"]
        diff = tot_depois - tot_antes
        print(f"  Lagunna em {h_la_17['dt']}:  R$ {h_la_17['patrimonio']:,.2f}")
        print(f"  EVEREST em {h_ev_17['dt']}:   R$ {h_ev_17['patrimonio']:,.2f}")
        print(f"  SOMA antes:                  R$ {tot_antes:,.2f}")
        print(f"  Lagunna em {h_la_18['dt']}:  R$ {h_la_18['patrimonio']:,.2f}")
        print(f"  Diferença:                   R$ {diff:+,.2f}")
        if abs(diff) < tot_antes * 0.01:
            print("  [OK] Incorporação consistente (diferença < 1%)")
        else:
            print("  [ATENCAO] Diferença relevante — verifique as cotas")
    print()

# ── CARTEIRA CONSOLIDADA ──────────────────────────────────────────────────────
cart_hist = []
pat_ini_cart = sum(f["patrim_ini"] for f in fundos) + VALOR_RF_CDI
cart_hist.append({"dt": DT_BASE, "patrimonio": round(pat_ini_cart, 2),
                  "rent_acum": 0.0, "var_diaria": 0.0,
                  "capt": 0.0, "resg": 0.0, "cc": 0.0,
                  "resg_acum": 0.0, "capt_acum": 0.0, "cc_acum": 0.0})

idx_cart = 1.0
resg_ac_cart = capt_ac_cart = cc_ac_cart = 0.0

for i, dt in enumerate(datas_todas):
    if dt < dt_base: continue
    pat_fundos = 0.0
    for f in fundos:
        if not ativo_em(f["cnpj_raw"], dt):
            continue
        h = next((x for x in f["historico"] if x["dt"] == dt), None)
        if h:
            pat_fundos += h["patrimonio"]
        else:
            # Forward-fill: usa ultimo patrimonio conhecido se a CVM ainda nao publicou
            anteriores = [x for x in f["historico"] if x["dt"] <= dt]
            if anteriores:
                pat_fundos += anteriores[-1]["patrimonio"]
    pat_rf  = round(rf_pat_em(dt), 2)
    pat_tot = round(pat_fundos + pat_rf, 2)

    fx        = fluxo_dia.get(dt, {"capt": 0.0, "resg": 0.0, "cc": 0.0})
    capt_d    = round(fx["capt"], 2)
    resg_d    = round(fx["resg"], 2)
    cc_d      = round(fx.get("cc", 0.0), 2)
    # No modo "neutro" o come-cotas sai da base de calculo, como um resgate.
    cc_fluxo  = cc_d if COME_COTAS_TRATAMENTO == "neutro" else 0.0
    fluxo_liq = capt_d - resg_d - cc_fluxo   # + entrou dinheiro, - saiu dinheiro
    resg_ac_cart += resg_d
    capt_ac_cart += capt_d
    cc_ac_cart   += cc_d

    # Retorno do dia neutralizando o fluxo: um resgate reduz o patrimonio
    # sem ser prejuizo, entao ele sai da base de comparacao.
    pat_ant  = cart_hist[-1]["patrimonio"]
    base_dia = pat_ant + fluxo_liq
    r        = (pat_tot / base_dia - 1) if base_dia else 0.0
    idx_cart *= (1 + r)

    cart_hist.append({
        "dt": dt, "patrimonio": pat_tot,
        "rent_acum": round((idx_cart - 1) * 100, 6),
        "var_diaria": round(r * 100, 6),
        "capt": capt_d, "resg": resg_d, "cc": cc_d,
        "resg_acum": round(resg_ac_cart, 2), "capt_acum": round(capt_ac_cart, 2),
        "cc_acum": round(cc_ac_cart, 2),
    })

cart_rent = cart_hist[-1]["rent_acum"] if cart_hist else 0.0

cart_na_ultima = next((h for h in reversed(cart_hist) if h["dt"] <= ultima_dt), cart_hist[-1] if cart_hist else None)
tot_fim_exib   = cart_na_ultima["patrimonio"] if cart_na_ultima else tot_fim
resg_exib      = cart_na_ultima["resg_acum"] if cart_na_ultima else 0.0
capt_exib      = cart_na_ultima["capt_acum"] if cart_na_ultima else 0.0
cc_exib        = cart_na_ultima.get("cc_acum", 0.0) if cart_na_ultima else 0.0
# Resultado em R$: o que voce resgatou ja e ganho realizado, e o que voce
# aportou nao e lucro. Ambos entram na conta. O come-cotas volta so no modo neutro.
_cc_aj         = cc_exib if COME_COTAS_TRATAMENTO == "neutro" else 0.0
tot_ganho_exib = round(tot_fim_exib + resg_exib + _cc_aj - capt_exib - tot_ini, 2)
tot_rent_exib  = cart_na_ultima["rent_acum"] if cart_na_ultima else 0.0
cart_rent_exib = tot_rent_exib
print(f"  CARTEIRA  R$ {tot_ini:,.2f} -> R$ {tot_fim_exib:,.2f}  |  Rent: {cart_rent_exib:+.4f}%")
print(f"            Resgates R$ {resg_exib:,.2f}  |  Aportes R$ {capt_exib:,.2f}  |  Resultado R$ {tot_ganho_exib:+,.2f}\n")

# ── PREVIA PARCIAL ────────────────────────────────────────────────────────────
# Numero NAO oficial: nos dias em que algum fundo ainda nao publicou, o
# cart_hist repete o ultimo patrimonio conhecido dele (forward-fill). Isso faz o
# fundo pendente contribuir com 0% de variacao, entao a previa tende a puxar a
# rentabilidade para baixo. Serve so como indicacao, e some quando o dado chega.
previa = None
if pendentes:
    _h = next((h for h in reversed(cart_hist) if h["dt"] <= dt_disponivel), None)
    if _h and _h["dt"] > ultima_dt:
        _cc_p  = _h.get("cc_acum", 0.0) if COME_COTAS_TRATAMENTO == "neutro" else 0.0
        previa = {
            "dt":    _h["dt"],
            "fim":   _h["patrimonio"],
            "rent":  _h["rent_acum"],
            "ganho": round(_h["patrimonio"] + _h["resg_acum"] + _cc_p
                           - _h["capt_acum"] - tot_ini, 2),
        }
        print(f"  PREVIA em {previa['dt']} (parcial, {len(pendentes)} fundo(s) sem informe): "
              f"R$ {previa['fim']:,.2f}  |  {previa['rent']:+.4f}%\n")

# ── GRUPOS VIRTUAIS ────────────────────────────────────────────────────────────
def get_fundo(cnpj_raw):
    return next((f for f in fundos if f["cnpj_raw"] == cnpj_raw), None)

def consolidar_grupo(nome, cor, cnpjs):
    dts = sorted(set(h["dt"] for c in cnpjs for f in [get_fundo(c)] if f for h in f["historico"]))
    pat_ini_grupo = sum(
        get_fundo(c)["patrim_ini"] for c in cnpjs if get_fundo(c)
    )
    hist_grupo = []
    idx_g = 1.0
    resg_ac_g = capt_ac_g = cc_ac_g = 0.0
    primeiro = True
    for dt in dts:
        if dt > ultima_dt: continue
        pat = 0.0
        capt_d = resg_d = cc_d = 0.0
        for c in cnpjs:
            f = get_fundo(c)
            if not f: continue
            if not ativo_em(c, dt): continue
            h = next((x for x in f["historico"] if x["dt"] == dt), None)
            if h:
                pat    += h["patrimonio"]
                capt_d += h.get("capt_ext", 0.0)
                resg_d += h.get("resg_ext", 0.0)
                cc_d   += h.get("cc", 0.0)
            else:
                # Forward-fill: usa último patrimônio conhecido se a CVM ainda não publicou
                anteriores = [x for x in f["historico"] if x["dt"] <= dt]
                if anteriores:
                    pat += anteriores[-1]["patrimonio"]
        capt_d = round(capt_d, 2); resg_d = round(resg_d, 2); cc_d = round(cc_d, 2)
        resg_ac_g += resg_d; capt_ac_g += capt_d; cc_ac_g += cc_d
        cc_fx = cc_d if COME_COTAS_TRATAMENTO == "neutro" else 0.0

        if primeiro:
            primeiro = False
        else:
            base_dia = hist_grupo[-1]["patrimonio"] + capt_d - resg_d - cc_fx
            r = (pat / base_dia - 1) if base_dia else 0.0
            idx_g *= (1 + r)
        _b = (hist_grupo[-1]["patrimonio"] + capt_d - resg_d - cc_fx) if hist_grupo else 0.0
        vd = round(((pat / _b) - 1) * 100, 6) if _b else 0.0
        hist_grupo.append({
            "dt": dt, "patrimonio": round(pat, 2),
            "rent_acum": round((idx_g - 1) * 100, 6), "var_diaria": vd,
            "capt": capt_d, "resg": resg_d, "cc": cc_d,
            "resg_acum": round(resg_ac_g, 2), "capt_acum": round(capt_ac_g, 2),
            "cc_acum": round(cc_ac_g, 2),
        })

    if not hist_grupo: return None
    pat_fim_grupo = hist_grupo[-1]["patrimonio"]
    rent_grupo    = hist_grupo[-1]["rent_acum"]
    resg_grupo    = hist_grupo[-1]["resg_acum"]
    capt_grupo    = hist_grupo[-1]["capt_acum"]
    cc_grupo      = hist_grupo[-1].get("cc_acum", 0.0)
    _ccg          = cc_grupo if COME_COTAS_TRATAMENTO == "neutro" else 0.0
    return {
        "nome": nome, "nome_curto": nome, "cnpj": "Grupo virtual", "cnpj_raw": "",
        "color": cor, "incorporado": "",
        "cota_ini": 0, "cota_fim": 0,
        "rent": rent_grupo, "patrim_ini": pat_ini_grupo, "patrim_fim": pat_fim_grupo,
        "ganho": round(pat_fim_grupo + resg_grupo + _ccg - capt_grupo - pat_ini_grupo, 2),
        "resg_total": resg_grupo, "capt_total": capt_grupo, "cc_total": cc_grupo,
        "dt_ini": hist_grupo[0]["dt"], "dt_fim": hist_grupo[-1]["dt"],
        "n_dias": len(hist_grupo), "historico": hist_grupo,
        "virtual": True,
    }

grupos = []
for _nome_g, _cor_g, _cnpjs_g in CFG["GRUPOS"]:
    _g = consolidar_grupo(_nome_g, _cor_g, _cnpjs_g)
    if _g:
        grupos.append(_g)
        print(f"  Grupo {_nome_g:26s} R$ {_g['patrim_ini']:,.2f} -> R$ {_g['patrim_fim']:,.2f}  |  {_g['rent']:+.4f}%")
    else:
        print(f"  Grupo {_nome_g}: sem dados")
print()

# ──────────────────────────────────────────────────────────────────────────────
# GERA HTML
# ──────────────────────────────────────────────────────────────────────────────

dados_json  = json.dumps(fundos,     ensure_ascii=False)
grupos_json = json.dumps(grupos,     ensure_ascii=False)
rf_json     = json.dumps(rf_hist,    ensure_ascii=False)
cart_json   = json.dumps(cart_hist,  ensure_ascii=False)
movs_json   = json.dumps([m for m in resgates_lista if m["dt"] <= ultima_dt], ensure_ascii=False)
totais_json = json.dumps({
    "ini": tot_ini, "fim": tot_fim_exib, "ganho": tot_ganho_exib, "rent": tot_rent_exib,
    "resg": resg_exib, "capt": capt_exib, "cc": cc_exib,
    "cc_modo": COME_COTAS_TRATAMENTO,
    "invest": round(tot_ini + capt_exib, 2),
    "dt_ini": fundos[0]["dt_ini"], "dt_fim": ultima_dt,
    "rf_ini": rf_ini, "rf_fim": rf_fim, "rf_rent": rf_rent, "rf_ganho": rf_ganho, "rf_resg": rf_resg, "rf_capt": rf_capt,
    "cart_rent": cart_rent_exib,
    "cdi_color": CORES["cdi"],
    "cart_color": "#C084FC",
}, ensure_ascii=False)

# ── TIMESTAMP EM HORÁRIO DE BRASÍLIA (BRT = UTC-3) ────────────────────────────
BRT = timezone(timedelta(hours=-3))
gerado_em = datetime.now(BRT).strftime("%d/%m/%Y %H:%M")

# ── BANNER DE DEFASAGEM ───────────────────────────────────────────────────────
def _br(dt):
    return f"{dt[8:10]}/{dt[5:7]}/{dt[0:4]}"

def _brl(v):
    return "R$ " + f"{v:,.2f}".replace(",", "@").replace(".", ",").replace("@", ".")

AVISO_HTML = ""
if pendentes:
    _linhas = "".join(
        f'<li><span class="av-sq" style="background:{f["color"]}"></span>'
        f'<b>{f["nome_curto"]}</b> &mdash; ultimo informe em {_br(f["dt_fim"])}</li>'
        for f in pendentes
    )
    _previa_html = ""
    if previa:
        _cls = "pos" if previa["rent"] >= 0 else "neg"
        _sig = "+" if previa["ganho"] >= 0 else "&minus;"
        _previa_html = (
            '<div class="av-previa">'
            f'<div class="av-previa-lbl">Previa em {_br(previa["dt"])} '
            '&mdash; parcial, nao oficial</div>'
            '<div class="av-previa-vals">'
            f'<span>{_brl(previa["fim"])}</span>'
            f'<span class="{_cls}">{previa["rent"]:+.4f}%</span>'
            f'<span class="{_cls}">{_sig}{_brl(abs(previa["ganho"]))}</span>'
            '</div>'
            '<div class="av-previa-nota">Os fundos sem informe entram com o ultimo '
            'patrimonio conhecido, entao contribuem com 0% de variacao no periodo '
            'em aberto. O numero tende a subestimar a carteira.</div>'
            '</div>'
        )
    AVISO_HTML = (
        '<div class="aviso">'
        '<div class="av-top">&#9888;&#65039; Dados parciais &mdash; consolidado congelado em '
        f'{_br(ultima_dt)}</div>'
        f'<div class="av-txt">A CVM ja publicou ate {_br(dt_disponivel)}, mas '
        f'{"1 fundo ainda nao entregou" if len(pendentes) == 1 else f"{len(pendentes)} fundos ainda nao entregaram"} '
        'o informe. O total da carteira so avanca quando todos publicarem.</div>'
        f'<ul class="av-lista">{_linhas}</ul>'
        f'{_previa_html}'
        '</div>'
    )

HTML = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Dashboard CVM """ + str(ANO) + """</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.js"></script>
<style>
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;600;700&family=IBM+Plex+Sans:wght@400;500;600&display=swap');
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
body{font-family:'IBM Plex Sans',sans-serif;background:#090d18;color:#dde2f0;min-height:100vh;font-size:14px}
a{color:inherit}
header{background:#0c1020;border-bottom:1px solid #1a2035;padding:16px 28px;display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px}
.logo{font-family:'IBM Plex Mono',monospace;font-size:12px;font-weight:700;letter-spacing:.1em;color:#1D9E75;text-transform:uppercase}
.sub{font-size:10px;color:#8892a8;margin-top:3px;font-family:'IBM Plex Mono',monospace}
.gerado{font-size:10px;color:#8892a8;font-family:'IBM Plex Mono',monospace}
main{padding:22px 28px;max-width:1300px;margin:0 auto}
.slbl{font-family:'IBM Plex Mono',monospace;font-size:10px;font-weight:700;color:#8892a8;text-transform:uppercase;letter-spacing:.12em;margin-bottom:12px;padding-bottom:7px;border-bottom:1px solid #1a2035;margin-top:24px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:8px}
.card{background:#0f1525;border:1px solid #1a2035;border-radius:8px;padding:16px 18px}
.card .lbl{font-size:10px;color:#8892a8;text-transform:uppercase;letter-spacing:.08em;font-family:'IBM Plex Mono',monospace;margin-bottom:6px}
.card .val{font-size:18px;font-weight:600;font-family:'IBM Plex Mono',monospace}
.card .sub{font-size:10px;color:#8892a8;margin-top:4px;font-family:'IBM Plex Mono',monospace}
.pos{color:#1D9E75} .neg{color:#D85A30}
.tab-row{display:flex;gap:8px;margin-bottom:14px;flex-wrap:wrap}
.tab{font-size:11px;padding:6px 14px;border-radius:6px;border:1px solid #1a2035;background:transparent;color:#8892a8;cursor:pointer;font-family:'IBM Plex Mono',monospace;transition:all .15s}
.tab.active{background:#1a2840;color:#378ADD;border-color:#378ADD}
.legend{display:flex;flex-wrap:wrap;gap:14px;margin-bottom:12px}
.legend-item{display:flex;align-items:center;gap:6px;font-size:11px;color:#888;font-family:'IBM Plex Mono',monospace}
.legend-sq{width:10px;height:10px;border-radius:2px;flex-shrink:0}
.cbox{background:#0f1525;border:1px solid #1a2035;border-radius:8px;padding:18px 20px;margin-bottom:8px}
.fgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:14px;margin-bottom:8px}
.fc{background:#0f1525;border:1px solid #1a2035;border-radius:8px;padding:16px;cursor:pointer;transition:border-color .15s}
.fc:hover,.fc.active{border-color:#378ADD;background:#0d1828}
.fc-top{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:10px}
.fc-nome{font-size:11px;font-weight:600;max-width:175px;line-height:1.5}
.fc-cnpj{font-size:9px;color:#8892a8;margin-top:2px;font-family:'IBM Plex Mono',monospace}
.badge{border-radius:4px;padding:4px 10px;font-size:12px;font-weight:700;font-family:'IBM Plex Mono',monospace;white-space:nowrap}
.fc-row{display:flex;justify-content:space-between;margin-top:5px;font-size:10px}
.fc-lbl{color:#8892a8} .fc-val{font-family:'IBM Plex Mono',monospace}
.dbox{background:#0f1525;border:1px solid #378ADD;border-radius:8px;padding:20px 24px;margin-bottom:8px;display:none}
.dbox.show{display:block}
.dh{display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px;margin-bottom:16px;align-items:flex-start}
.dt{font-family:'IBM Plex Mono',monospace;font-size:11px;font-weight:700;color:#1D9E75;text-transform:uppercase;letter-spacing:.1em}
.ds{font-size:10px;color:#8892a8;margin-top:3px;font-family:'IBM Plex Mono',monospace}
.mgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;margin-top:16px}
.mbox{background:#090d18;border-radius:6px;padding:10px 12px}
.mlbl{font-size:9px;color:#8892a8;text-transform:uppercase;letter-spacing:.08em;font-family:'IBM Plex Mono',monospace}
.mval{font-size:11px;margin-top:4px;font-family:'IBM Plex Mono',monospace}
.pie-wrap{display:grid;grid-template-columns:220px 1fr;gap:20px;align-items:center}
.pie-info{display:flex;flex-direction:column;gap:10px}
.pie-row{display:flex;align-items:center;gap:10px;font-size:12px}
.aviso{background:#1d1409;border:1px solid #6b4a12;border-left:3px solid #BA7517;border-radius:8px;padding:14px 16px;margin-top:18px}
.av-top{font-family:'IBM Plex Mono',monospace;font-size:11px;font-weight:700;color:#E0A040;letter-spacing:.04em}
.av-txt{font-size:11px;color:#b9a882;margin-top:6px;line-height:1.6}
.av-lista{list-style:none;margin-top:8px;display:flex;flex-direction:column;gap:4px}
.av-lista li{font-size:11px;font-family:'IBM Plex Mono',monospace;color:#c9b58f;display:flex;align-items:center;gap:7px}
.av-sq{width:8px;height:8px;border-radius:2px;flex-shrink:0}
.av-previa{margin-top:12px;padding-top:10px;border-top:1px dashed #6b4a12}
.av-previa-lbl{font-size:9px;color:#9a8a6a;text-transform:uppercase;letter-spacing:.08em;font-family:'IBM Plex Mono',monospace}
.av-previa-vals{display:flex;flex-wrap:wrap;gap:16px;margin-top:5px;font-family:'IBM Plex Mono',monospace;font-size:14px;font-weight:600}
.av-previa-nota{font-size:10px;color:#8c7c5e;margin-top:6px;line-height:1.6}
.tab-info{font-size:10px;color:#8892a8;font-family:'IBM Plex Mono',monospace;margin:-4px 0 12px;line-height:1.6}
.dd-tab{width:100%;border-collapse:collapse;margin-top:14px;font-family:'IBM Plex Mono',monospace;font-size:11px}
.dd-tab th{font-size:9px;color:#8892a8;text-transform:uppercase;letter-spacing:.08em;font-weight:600;text-align:right;padding:6px 8px;border-bottom:1px solid #1a2035}
.dd-tab td{text-align:right;padding:7px 8px;border-bottom:1px solid #141b2e}
.dd-tab th:first-child,.dd-tab td:first-child{text-align:left}
.dd-wrap{overflow-x:auto}
.anos{display:flex;gap:6px}
.anos a{font-family:'IBM Plex Mono',monospace;font-size:12px;font-weight:700;padding:6px 14px;border-radius:6px;border:1px solid #1a2035;color:#8892a8;text-decoration:none;transition:all .15s}
.anos a:hover{border-color:#378ADD;color:#dde2f0}
.anos a.atual{background:#1a2840;color:#378ADD;border-color:#378ADD}
.arquivo{font-size:10px;color:#E0A040;font-family:'IBM Plex Mono',monospace;margin-top:3px}
@media(max-width:600px){main{padding:14px}header{padding:12px 14px}.pie-wrap{grid-template-columns:1fr}}
.cal-sel{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:14px}
.cal-sel .tab{font-size:10px;padding:4px 10px}
.cal-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:18px}
.cal-mes-h{display:flex;justify-content:space-between;align-items:baseline;font-family:'IBM Plex Mono',monospace;font-size:11px;font-weight:700;color:#dde2f0;margin-bottom:6px;text-transform:uppercase;letter-spacing:.06em}
.cal-mes-h .tot{font-size:11px}
.cal-wk{display:grid;grid-template-columns:repeat(5,1fr);gap:3px}
.cal-dow{font-family:'IBM Plex Mono',monospace;font-size:9px;color:#5c6680;text-align:center;padding-bottom:2px}
.cal-d{position:relative;border-radius:4px;height:40px;background:#141b2e;display:flex;align-items:center;justify-content:center;font-family:'IBM Plex Mono',monospace;font-size:11px;font-weight:600;cursor:default}
.cal-d .n{position:absolute;top:2px;left:4px;font-size:8px;font-weight:400;color:#8892a8}
.cal-d.vazio{background:transparent}
.cal-d.sem{color:#3d4660;font-weight:400}
.cal-d .mk{position:absolute;top:3px;right:3px;width:6px;height:6px;border-radius:50%}
.cal-leg{display:flex;flex-wrap:wrap;gap:14px;margin-top:14px;font-size:10px;color:#8892a8;font-family:'IBM Plex Mono',monospace}
.cal-leg span{display:inline-flex;align-items:center;gap:5px}
.cal-leg i{display:inline-block;width:8px;height:8px;border-radius:50%}
</style>
</head>
<body>
<header>
  <div>
    <div class="logo">&#128202; Dashboard CVM &middot; Rentabilidade """ + str(ANO) + """</div>
    <div class="sub" id="headerSub"></div>
    <div class="arquivo" id="anoArquivo" style="display:none"></div>
  </div>
  <nav class="anos" id="anosNav" aria-label="Ano do dashboard"></nav>
  <div class="gerado">Gerado em """ + gerado_em + """ &nbsp;·&nbsp; Última publicação CVM: """ + ultima_dt + """</div>
</header>
<main>
""" + AVISO_HTML + """
  <div class="slbl">Resumo da carteira</div>
  <div class="cards" id="summaryCards"></div>

  <div class="slbl">Evolucao """ + str(ANO) + """</div>
  <div class="cbox">
    <div class="tab-row">
      <button class="tab active" onclick="setTab('acum')">Rent. acumulada %</button>
      <button class="tab"        onclick="setTab('patrim')">Patrimonio R$</button>
      <button class="tab"        onclick="setTab('diario')">Variacao diaria %</button>
      <button class="tab"        onclick="setTab('mensal')">Barras mensais %</button>
      <button class="tab"        onclick="setTab('vol')">Volatilidade %</button>
      <button class="tab"        onclick="setTab('dd')">Maiores quedas %</button>
    </div>
    <div class="tab-info" id="tabInfo" style="display:none"></div>
    <div class="legend" id="legend"></div>
    <div id="calDiario" style="display:none"></div>
    <div id="mesSel" style="display:none"></div>
    <div id="mainWrap" style="position:relative;width:100%;height:400px">
      <canvas id="mainChart" role="img" aria-label="Grafico de evolucao dos fundos em """ + str(ANO) + """"></canvas>
    </div>
    <div id="ddLista" style="display:none"></div>
  </div>

  <div class="slbl">Fundos individuais &mdash; clique para detalhar</div>
  <div class="fgrid" id="fundosGrid"></div>

  <div class="dbox" id="detailBox">
    <div class="dh">
      <div><div class="dt" id="detTitle"></div><div class="ds" id="detSub"></div></div>
      <div class="tab-row" style="margin-bottom:0">
        <button class="tab active" onclick="setDTab('cota')">Cota</button>
        <button class="tab"        onclick="setDTab('rent')">Rent. acum %</button>
        <button class="tab"        onclick="setDTab('patrim')">Patrimonio R$</button>
        <button class="tab"        onclick="setDTab('diario')">Var. diaria %</button>
      </div>
    </div>
    <div style="position:relative;width:100%;height:240px">
      <canvas id="detChart" role="img" aria-label="Grafico detalhado do fundo selecionado"></canvas>
    </div>
    <div class="mgrid" id="detMeta"></div>
  </div>

  <div id="movsSection" style="display:none">
    <div class="slbl">Resgates e aportes &mdash; <span id="lblMovsTot" style="color:#dde2f0;font-weight:400"></span></div>
    <div class="cbox"><div id="movsBox"></div></div>
  </div>

  <div class="slbl">Composicao da carteira &mdash; <span id="lblDataComp" style="color:#dde2f0;font-weight:400"></span></div>
  <div class="cbox">
    <div class="pie-wrap">
      <div style="position:relative;height:220px">
        <canvas id="pieChart" role="img" aria-label="Composicao da carteira por patrimonio atual"></canvas>
      </div>
      <div class="pie-info" id="pieInfo"></div>
    </div>
  </div>
</main>

<script>
const DADOS  = """ + dados_json  + """;
const GRUPOS = """ + grupos_json + """;
const RF     = """ + rf_json     + """;
const CART   = """ + cart_json   + """;
const MOVS   = """ + movs_json   + """;
const TOTAIS = """ + totais_json + """;
const ANO_PAGINA = """ + str(ANO) + """;
// Abas de ano: a lista vem de anos.json na raiz do site, assim uma pagina de um
// ano encerrado (congelada) continua mostrando os anos que vierem depois.
(function(){
  const raiz = location.pathname.replace(/(controle\\/|\\d{4}\\/)?(index\\.html)?$/, '');
  fetch(raiz + 'anos.json', {cache: 'no-store'}).then(r => r.ok ? r.json() : null).then(cfg => {
    if (!cfg || !cfg.anos || cfg.anos.length < 2) return;
    const nav = document.getElementById('anosNav');
    nav.innerHTML = cfg.anos.map(a => {
      const href = a === cfg.principal ? raiz : raiz + a + '/';
      return '<a href="' + href + '"' + (a === ANO_PAGINA ? ' class="atual" aria-current="page"' : '') + '>' + a + '</a>';
    }).join('');
    if (ANO_PAGINA !== cfg.principal) {
      const el = document.getElementById('anoArquivo');
      el.textContent = 'Arquivo de ' + ANO_PAGINA + ' — posicao final do ano';
      el.style.display = '';
    }
  }).catch(() => {});
})();

const fmtBRL  = v => 'R$\u00a0' + Number(v).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
const fmtPct  = v => (v>=0?'+':'')+Number(v).toFixed(4)+'%';
const fmtCota = v => Number(v).toFixed(8);
const fmtQtd  = v => Number(v).toLocaleString('pt-BR',{minimumFractionDigits:3,maximumFractionDigits:3});

document.getElementById('headerSub').textContent =
  'Informe Diario \u00b7 ' + TOTAIS.dt_ini + ' \u2192 ' + TOTAIS.dt_fim + ' \u00b7 ' + DADOS.length + ' fundos + Renda Fixa CDI';

// ── CARDS RESUMO ─────────────────────────────────────────────────────────────
(function(){
  const T = TOTAIS;
  const cards = [
    {lbl:'Patrimonio inicial', val:fmtBRL(T.ini),   sub:'em '+T.dt_ini, cls:''},
    {lbl:'Patrimonio atual',   val:fmtBRL(T.fim),   sub:'em '+T.dt_fim, cls:''},
  ];
  cards.push({lbl:'Resgates', val:(T.resg>0?'\u2212':'')+fmtBRL(T.resg),
              sub:MOVS.filter(m=>m.tipo==='resgate'&&!m.interno).length+' resgate(s) no periodo',
              cls:T.resg>0?'neg':''});
  if(T.capt>0) cards.push({lbl:'Aportes', val:'+'+fmtBRL(T.capt), sub:'capital adicionado', cls:'pos'});
  if(T.cc>0) cards.push({lbl:'Come-cotas (IR)', val:'\u2212'+fmtBRL(T.cc),
              sub:T.cc_modo==='neutro'?'fora da rentabilidade (bruta)':'descontado da rentabilidade', cls:'neg'});
  cards.push(
    {lbl:'Resultado R$', val:(T.ganho>=0?'+':'')+fmtBRL(T.ganho), sub:T.resg>0?'ja considera os resgates':'no periodo', cls:T.ganho>=0?'pos':'neg'},
  );
  // Rentabilidade da carteira na semana, no mes e no ano (indice TWR, ja
  // neutraliza aportes/resgates). Base = ultimo dia antes do inicio do periodo.
  const fim = T.dt_fim;
  const iso = d => d.toISOString().slice(0,10);
  const dF  = new Date(fim+'T12:00:00Z');
  const seg = new Date(dF); seg.setUTCDate(dF.getUTCDate() - ((dF.getUTCDay()+6)%7));   // segunda-feira
  const ini_sem = iso(seg), ini_mes = fim.slice(0,8)+'01', ini_ano = fim.slice(0,5)+'01-01';
  function rentPer(arr, dtIni){
    const v = arr.filter(h=>h.dt<=fim);
    if(!v.length) return null;
    const ult = v[v.length-1];
    const base = [...v].reverse().find(h=>h.dt<dtIni) || v[0];
    return ((1+ult.rent_acum/100)/(1+base.rent_acum/100)-1)*100;
  }
  const br = d => d.slice(8,10)+'/'+d.slice(5,7);
  [['Rent. semana', ini_sem, 'desde '+br(ini_sem)],
   ['Rent. mês',    ini_mes, 'desde '+br(ini_mes)],
   ['Rent. ano',    ini_ano, T.cc>0?'bruta, sem efeito do IR':'ajustada por fluxo de caixa']].forEach(([lbl,dt,txt])=>{
    const rc = rentPer(CART, dt), rcdi = rentPer(RF, dt);
    if(rc===null) return;
    cards.push({lbl, val:fmtPct(rc), sub:txt+' \u00b7 CDI '+fmtPct(rcdi), cls:rc>=0?'pos':'neg'});
  });
  cards.forEach(c=>{
    document.getElementById('summaryCards').innerHTML +=
      `<div class="card"><div class="lbl">${c.lbl}</div><div class="val ${c.cls}">${c.val}</div><div class="sub">${c.sub}</div></div>`;
  });
})();

// ── LEGENDA ───────────────────────────────────────────────────────────────────
[{nome_curto:'RF CDI',color:TOTAIS.cdi_color},{nome_curto:'Carteira Total',color:TOTAIS.cart_color},...GRUPOS].forEach(f=>{
  document.getElementById('legend').innerHTML +=
    `<span class="legend-item"><span class="legend-sq" style="background:${f.color}${f.virtual?';opacity:0.7':''}"></span>${f.nome_curto}${f.virtual?' <span style="font-size:9px;color:#8892a8">(grupo)</span>':''}</span>`;
});

// ── GRAFICO PRINCIPAL ─────────────────────────────────────────────────────────
let mainChart, curTab='acum';

const ULTIMA_DT = TOTAIS.dt_fim;

const CARTV = CART.filter(h=>h.dt<=ULTIMA_DT);
// Marcadores nos dias em que houve resgate (laranja) ou aporte (verde)
const MK_R = CARTV.map(h=>(h.resg>0||h.capt>0||h.cc>0)?2.5:0);
const MK_C = CARTV.map(h=>h.resg>0?'#D85A30':(h.capt>0?'#1D9E75':(h.cc>0?'#7F77DD':'rgba(0,0,0,0)')));

// ── VOLATILIDADE E QUEDAS ─────────────────────────────────────────────────────
// Volatilidade: desvio-padrao das variacoes diarias numa janela movel de
// JANELA_VOL dias uteis, anualizado (x raiz de 252). As variacoes ja vem
// neutralizadas de aportes/resgates/come-cotas, entao so mede o mercado.
// Queda (drawdown): quanto a rentabilidade acumulada esta abaixo do maior
// valor ja atingido no ano. 0% = no pico.
const JANELA_VOL = 21;
function volMovel(hist){
  const r = hist.map(h=>h.var_diaria/100);
  return hist.map((h,i)=>{
    if(i<JANELA_VOL) return null;              // indice 0 e a base (31/12), sem variacao
    const w = r.slice(i-JANELA_VOL+1, i+1);
    const m = w.reduce((a,b)=>a+b,0)/w.length;
    const v = w.reduce((a,b)=>a+(b-m)*(b-m),0)/(w.length-1);
    return Math.sqrt(v*252)*100;
  });
}
function drawdown(hist){
  let pico = -Infinity;
  return hist.map(h=>{ const x=1+h.rent_acum/100; pico=Math.max(pico,x); return (x/pico-1)*100; });
}
function episodiosQueda(hist){
  const eps=[]; let iP=0, pico=1+hist[0].rent_acum/100, iF=-1, fundo=0;
  for(let i=1;i<hist.length;i++){
    const x=1+hist[i].rent_acum/100;
    if(x>=pico){
      if(fundo<0) eps.push({iP,iF,iR:i,queda:fundo});
      pico=x; iP=i; iF=-1; fundo=0;
    } else {
      const d=(x/pico-1)*100;
      if(d<fundo){ fundo=d; iF=i; }
    }
  }
  if(fundo<0) eps.push({iP,iF,iR:null,queda:fundo});
  return eps.sort((a,b)=>a.queda-b.queda).slice(0,5).map(e=>({
    pico:hist[e.iP].dt, fundo:hist[e.iF].dt, rec:e.iR===null?null:hist[e.iR].dt,
    queda:e.queda, diasQueda:e.iF-e.iP, diasRec:e.iR===null?null:e.iR-e.iF,
  }));
}
const fmtDtBR = d=>d.split('-').reverse().join('/');
const SERIES_RISCO = [
  {nome:'Carteira Total', color:TOTAIS.cart_color, hist:CARTV},
  ...GRUPOS.map(g=>({nome:g.nome_curto, color:g.color, hist:g.historico.filter(h=>h.dt<=ULTIMA_DT)})),
];
let ddSel = 0;
function renderDDLista(){
  const s = SERIES_RISCO[ddSel];
  const eps = episodiosQueda(s.hist);
  let html = '<div class="cal-sel" style="margin-top:16px">' + SERIES_RISCO.map((x,i)=>
    `<button class="tab${i===ddSel?' active':''}" onclick="ddSel=${i};renderDDLista()">`+
    `<span class="legend-sq" style="display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:6px;background:${x.color}"></span>${x.nome}</button>`).join('') + '</div>';
  if(!eps.length){
    html += '<div class="tab-info" style="margin-top:8px">Nenhuma queda no periodo: a serie so subiu.</div>';
  } else {
    html += '<div class="dd-wrap"><table class="dd-tab"><thead><tr><th>#</th><th>Queda</th><th>Pico</th><th>Fundo</th><th>Dias caindo</th><th>Recuperou em</th><th>Dias p/ recuperar</th></tr></thead><tbody>'+
      eps.map((e,i)=>`<tr><td>${i+1}</td><td class="neg">${fmtNum(e.queda,2)}%</td><td>${fmtDtBR(e.pico)}</td><td>${fmtDtBR(e.fundo)}</td>`+
        `<td>${e.diasQueda}</td><td>${e.rec?fmtDtBR(e.rec):'<span style="color:#E0A040">ainda abaixo do pico</span>'}</td><td>${e.diasRec===null?'—':e.diasRec}</td></tr>`).join('')+
      '</tbody></table></div><div class="tab-info" style="margin-top:8px">Dias uteis. Queda medida do pico ao fundo na rentabilidade acumulada do ano.</div>';
  }
  document.getElementById('ddLista').innerHTML = html;
}

function getDS(tab){
  const key = tab==='acum'?'rent_acum':tab==='patrim'?'patrimonio':'var_diaria';
  const marca = {pointRadius:MK_R,pointHoverRadius:MK_R.map(r=>r?5:0),pointBackgroundColor:MK_C,pointBorderColor:MK_C};
  if(tab==='vol' || tab==='dd'){
    const f = tab==='vol' ? volMovel : drawdown;
    const RFV = RF.filter(h=>h.dt<=ULTIMA_DT);
    return [
      {label:'RF CDI',data:f(RFV),borderColor:TOTAIS.cdi_color,backgroundColor:'transparent',borderWidth:2,pointRadius:0,borderDash:[6,3],tension:0.1},
      Object.assign({label:'Carteira Total',data:f(CARTV),borderColor:TOTAIS.cart_color,
        backgroundColor:tab==='dd'?TOTAIS.cart_color+'22':'transparent',fill:tab==='dd'?'origin':false,borderWidth:3,tension:0.1},marca),
      ...GRUPOS.map(g=>({label:g.nome_curto,data:f(g.historico.filter(h=>h.dt<=ULTIMA_DT)),borderColor:g.color,backgroundColor:'transparent',borderWidth:2,pointRadius:0,borderDash:[3,3],tension:0.1})),
    ];
  }
  if(tab==='patrim'){
    return [
      Object.assign({label:'Carteira Total',data:CARTV.map(h=>h[key]),borderColor:TOTAIS.cart_color,backgroundColor:TOTAIS.cart_color+'18',fill:true,borderWidth:3,tension:0.1},marca),
    ];
  }
  return [
    {label:'RF CDI',data:RF.filter(h=>h.dt<=ULTIMA_DT).map(h=>h[key]),borderColor:TOTAIS.cdi_color,backgroundColor:'transparent',borderWidth:2,pointRadius:0,borderDash:[6,3],tension:0.1},
    Object.assign({label:'Carteira Total',data:CARTV.map(h=>h[key]),borderColor:TOTAIS.cart_color,backgroundColor:'transparent',borderWidth:3,tension:0.1},marca),
    ...GRUPOS.map(g=>({label:g.nome_curto,data:g.historico.filter(h=>h.dt<=ULTIMA_DT).map(h=>h[key]),borderColor:g.color,backgroundColor:'transparent',borderWidth:2,pointRadius:0,borderDash:[3,3],tension:0.1})),
  ];
}

function fmtY(tab,v){
  if(tab==='patrim') return 'R$'+Number(v/1000).toFixed(0)+'k';
  if(v===null||v===undefined) return '—';
  return Number(v).toFixed(tab==='diario'?4:2)+'%';
}

function renderMain(tab){
  const labels = CART.filter(h=>h.dt<=ULTIMA_DT).map(h=>h.dt.slice(5));
  if(mainChart) mainChart.destroy();
  mainChart = new Chart(document.getElementById('mainChart'),{
    type:'line', data:{labels,datasets:getDS(tab)},
    options:{responsive:true,maintainAspectRatio:false,
      interaction:{mode:'index',intersect:false},
      plugins:{legend:{display:false},tooltip:{callbacks:{
        label:ctx=>`  ${ctx.dataset.label}: ${fmtY(tab,ctx.parsed.y)}`,
        afterBody:items=>{
          const h = CARTV[items[0].dataIndex]; if(!h) return '';
          const l = [];
          if(h.resg>0) l.push('\u25cf Resgate: \u2212'+fmtBRL(h.resg));
          if(h.capt>0) l.push('\u25cf Aporte: +'+fmtBRL(h.capt));
          if(h.cc>0)   l.push('\u25cf Come-cotas (IR): \u2212'+fmtBRL(h.cc));
          return l;
        }
      }}},
      scales:{
        x:{ticks:{autoSkip:true,maxTicksLimit:10,color:'#8892a8',font:{size:10}},grid:{color:'rgba(255,255,255,0.04)'}},
        y:{ticks:{color:'#8892a8',font:{size:12},callback:v=>fmtY(tab,v)},grid:{color:'rgba(255,255,255,0.04)'}},
      },
    },
  });
}

// ── CALENDARIO DE VARIACAO DIARIA ────────────────────────────────────────────
// Mostra cada dia util com o numero da variacao (%), cor verde/vermelha
// proporcional ao tamanho do movimento. Ponto no canto = resgate/aporte/come-cotas.
const CAL_SERIES = [
  {nome:'Carteira Total', color:TOTAIS.cart_color, hist:CARTV},
  {nome:'RF CDI',         color:TOTAIS.cdi_color,  hist:RF.filter(h=>h.dt<=ULTIMA_DT)},
  ...GRUPOS.map(g=>({nome:g.nome_curto, color:g.color, hist:g.historico.filter(h=>h.dt<=ULTIMA_DT)})),
];
let calSel = 0;
const MESES = ['Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez'];
const fmtNum = (v,d)=>(v>0?'+':'')+Number(v).toLocaleString('pt-BR',{minimumFractionDigits:d,maximumFractionDigits:d});

function renderCal(){
  const box = document.getElementById('calDiario');
  const serie = CAL_SERIES[calSel];
  const mapa = {}; serie.hist.forEach(h=>{ mapa[h.dt]=h.var_diaria; });
  const mapaC = {}; CARTV.forEach(h=>{ mapaC[h.dt]=h; });
  const todas = CAL_SERIES.map(s=>{ const m={}; s.hist.forEach(h=>{m[h.dt]=h.var_diaria;}); return m; });

  // escala de cor: percentil 90 do |var| da serie (evita que um dia extremo apague o resto)
  const abs = serie.hist.slice(1).map(h=>Math.abs(h.var_diaria)).filter(v=>v>0).sort((a,b)=>a-b);
  const esc = abs.length ? Math.max(abs[Math.floor(abs.length*0.9)], 0.01) : 1;
  const cor = v=>{
    const a = Math.min(Math.abs(v)/esc,1)*0.75+0.12;
    return v>=0 ? `rgba(29,158,117,${a.toFixed(2)})` : `rgba(216,90,48,${a.toFixed(2)})`;
  };

  let html = '<div class="cal-sel">' + CAL_SERIES.map((s,i)=>
    `<button class="tab${i===calSel?' active':''}" onclick="calSel=${i};renderCal()">`+
    `<span class="legend-sq" style="display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:6px;background:${s.color}"></span>${s.nome}</button>`).join('') + '</div>';

  html += '<div class="cal-grid">';
  const ini = new Date(serie.hist[0].dt+'T12:00:00'); ini.setDate(ini.getDate()+1);
  const fim = new Date(ULTIMA_DT+'T12:00:00');
  for(let y=ini.getFullYear(), m=ini.getMonth(); new Date(y,m,1)<=fim; m===11?(y++,m=0):m++){
    let cells='', fator=1, tem=false;
    const d1 = new Date(y,m,1,12);
    let dow = d1.getDay(); // 0 dom .. 6 sab
    const pad = (dow===0||dow===6) ? 0 : dow-1;
    for(let k=0;k<pad;k++) cells+='<div class="cal-d vazio"></div>';
    for(let d=new Date(d1); d.getMonth()===m && d<=fim; d.setDate(d.getDate()+1)){
      const wd=d.getDay(); if(wd===0||wd===6) continue;
      const dt = d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
      const v = mapa[dt];
      if(v===undefined){
        cells+=`<div class="cal-d sem" title="${dt.split('-').reverse().join('/')} · sem dado (feriado ou sem publicacao)"><span class="n">${d.getDate()}</span>–</div>`;
        continue;
      }
      tem=true; fator*=1+v/100;
      const hc = mapaC[dt]||{};
      let tip = dt.split('-').reverse().join('/');
      CAL_SERIES.forEach((s,i)=>{ if(todas[i][dt]!==undefined) tip+=`\\n${s.nome}: ${fmtNum(todas[i][dt],4)}%`; });
      let mk='';
      if(hc.resg>0){ tip+='\\nResgate: −'+fmtBRL(hc.resg); mk='#D85A30'; }
      if(hc.capt>0){ tip+='\\nAporte: +'+fmtBRL(hc.capt); mk=mk||'#1D9E75'; }
      if(hc.cc>0)  { tip+='\\nCome-cotas (IR): −'+fmtBRL(hc.cc); mk=mk||'#7F77DD'; }
      cells+=`<div class="cal-d" style="background:${cor(v)};color:#fff" title="${tip}"><span class="n">${d.getDate()}</span>${fmtNum(v,2)}${mk?`<span class="mk" style="background:${mk};border:1px solid #fff"></span>`:''}</div>`;
    }
    const tot=(fator-1)*100;
    html += `<div><div class="cal-mes-h"><span>${MESES[m]} ${y}</span>${tem?`<span class="tot ${tot>=0?'pos':'neg'}">${fmtNum(tot,2)}%</span>`:''}</div>`+
      '<div class="cal-wk">'+['Seg','Ter','Qua','Qui','Sex'].map(x=>`<div class="cal-dow">${x}</div>`).join('')+cells+'</div></div>';
  }
  html += '</div>';
  html += '<div class="cal-leg"><span>Valores em % do dia · total do mes composto ao lado do nome · passe o mouse para ver todas as series</span>'+
    '<span><i style="background:#D85A30"></i>resgate</span><span><i style="background:#1D9E75"></i>aporte</span><span><i style="background:#7F77DD"></i>come-cotas</span></div>';
  box.innerHTML = html;
}

// ── BARRAS MENSAIS ───────────────────────────────────────────────────────────
// Rentabilidade de cada mes = variacoes diarias do mes compostas (mesma conta
// do total ao lado do nome do mes no calendario). A serie escolhida aparece ao
// lado do CDI do mesmo mes.
let mesSerie = 0;
function rentMensal(hist){
  const f = {};
  hist.slice(1).forEach(h=>{ const k=h.dt.slice(0,7); f[k]=(f[k]===undefined?1:f[k])*(1+h.var_diaria/100); });
  Object.keys(f).forEach(k=>{ f[k]=(f[k]-1)*100; });
  return f;
}
// Escreve o valor na ponta de cada barra da serie escolhida
const rotuloBarras = {id:'rotuloBarras', afterDatasetsDraw(chart){
  const c = chart.ctx, bars = chart.getDatasetMeta(0).data, vals = chart.data.datasets[0].data;
  c.save();
  c.font = "600 "+(chart.width<500?9:11)+"px 'IBM Plex Mono',monospace";
  c.fillStyle = '#dde2f0'; c.textAlign = 'center';
  bars.forEach((b,i)=>{
    const v = vals[i]; if(v===null) return;
    c.textBaseline = v>=0?'bottom':'top';
    c.fillText(fmtNum(v,chart.width<500?1:2), b.x, b.y+(v>=0?-4:4));
  });
  c.restore();
}};
function renderMensal(){
  const s = CAL_SERIES[mesSerie], ehCDI = s.nome==='RF CDI';
  const sq = cor=>`<span class="legend-sq" style="display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:6px;background:${cor}"></span>`;
  document.getElementById('mesSel').innerHTML = '<div class="cal-sel">' + CAL_SERIES.map((x,i)=>
    `<button class="tab${i===mesSerie?' active':''}" onclick="mesSerie=${i};renderMensal()">${sq(x.color)}${x.nome}</button>`).join('') + '</div>'+
    (ehCDI?'':`<div class="legend"><span class="legend-item">${sq(s.color)}${s.nome}</span><span class="legend-item">${sq('#5c6680')}CDI do mes</span></div>`);
  const rs = rentMensal(s.hist), rc = rentMensal(RF.filter(h=>h.dt<=ULTIMA_DT));
  const meses = Object.keys(rentMensal(CARTV)).sort();
  const val = (m,k)=>m[k]===undefined?null:m[k];
  const barra = {borderRadius:4,maxBarThickness:34,categoryPercentage:0.78,barPercentage:0.92};
  const datasets = [Object.assign({label:s.nome,data:meses.map(k=>val(rs,k)),backgroundColor:s.color},barra)];
  if(!ehCDI) datasets.push(Object.assign({label:'CDI',data:meses.map(k=>val(rc,k)),backgroundColor:'#5c6680'},barra));
  if(mainChart) mainChart.destroy();
  mainChart = new Chart(document.getElementById('mainChart'),{
    type:'bar', data:{labels:meses.map(k=>MESES[Number(k.slice(5))-1]),datasets}, plugins:[rotuloBarras],
    options:{responsive:true,maintainAspectRatio:false,
      interaction:{mode:'index',intersect:false},
      plugins:{legend:{display:false},tooltip:{callbacks:{
        title:items=>{ const k=meses[items[0].dataIndex];
          return MESES[Number(k.slice(5))-1]+'/'+k.slice(0,4)+(k===ULTIMA_DT.slice(0,7)?' (ate '+fmtDtBR(ULTIMA_DT)+')':''); },
        label:ctx=>`  ${ctx.dataset.label}: ${ctx.parsed.y===null?'—':fmtNum(ctx.parsed.y,2)+'%'}`,
        afterBody:items=>{
          const k = meses[items[0].dataIndex];
          if(ehCDI || rs[k]===undefined || rc[k]===undefined) return '';
          return 'Diferenca p/ CDI: '+fmtNum(rs[k]-rc[k],2)+' p.p.';
        },
      }}},
      scales:{
        x:{ticks:{autoSkip:false,maxRotation:0,color:'#8892a8',font:{size:10}},grid:{display:false}},
        y:{grace:'10%',ticks:{color:'#8892a8',font:{size:12},callback:v=>fmtNum(v,1)+'%'},
           grid:{color:c=>c.tick.value===0?'rgba(255,255,255,0.28)':'rgba(255,255,255,0.04)'}},
      },
    },
  });
}

const TAB_INFO = {
  mensal: 'Rentabilidade de cada mes (variacoes diarias compostas), ao lado do CDI do mesmo mes. O mes corrente vai ate '+fmtDtBR(ULTIMA_DT)+'.',
  vol: 'Volatilidade anualizada das variacoes diarias numa janela movel de '+JANELA_VOL+' dias uteis. '+
       'Aparece a partir do '+(JANELA_VOL+1)+'o dia util do ano. Quanto mais alta, mais o valor oscila.',
  dd:  'Distancia do maior valor ja atingido no ano (0% = no pico). Abaixo do grafico, as 5 maiores quedas e quanto tempo levou para recuperar.',
};
function setTab(tab){
  curTab=tab;
  const TABS=['acum','patrim','diario','mensal','vol','dd'];
  document.querySelectorAll('.cbox .tab-row .tab').forEach((b,i)=>{
    if(i<TABS.length) b.classList.toggle('active',TABS[i]===tab);
  });
  const cal = tab==='diario';
  document.getElementById('calDiario').style.display = cal?'block':'none';
  document.getElementById('mainWrap').style.display  = cal?'none':'block';
  document.getElementById('legend').style.display    = (cal||tab==='mensal')?'none':'flex';
  document.getElementById('mesSel').style.display    = tab==='mensal'?'block':'none';
  const info = document.getElementById('tabInfo');
  info.textContent = TAB_INFO[tab]||''; info.style.display = TAB_INFO[tab]?'block':'none';
  document.getElementById('ddLista').style.display = tab==='dd'?'block':'none';
  if(cal){ renderCal(); return; }
  if(tab==='mensal'){ renderMensal(); return; }
  if(tab==='dd') renderDDLista();
  renderMain(tab);
}
renderMain('acum');

// ── CARDS FUNDOS ──────────────────────────────────────────────────────────────
let activeIdx=null, detChart=null, dTab='cota';

DADOS.forEach((f,i)=>{
  const pc=f.rent>=0?'pos':'neg';
  const qt=f.historico[f.historico.length-1].cotas_qt;
  const card=document.createElement('div');
  card.className='fc';
  card.innerHTML=`
    <div class="fc-top">
      <div><div class="fc-nome">${f.nome}${f.incorporado ? ` <span style="font-size:9px;background:#D85A3022;color:#D85A30;border-radius:3px;padding:2px 6px">ENCERRADO</span>` : ''}</div><div class="fc-cnpj">${f.cnpj}${f.incorporado ? `<br><span style="color:#D85A30">${f.incorporado}</span>` : ''}</div></div>
      <div class="badge ${pc}" style="background:${f.color}22;color:${f.color}">${fmtPct(f.rent)}</div>
    </div>
    <div class="fc-row"><span class="fc-lbl">Cotas atuais</span><span class="fc-val">${fmtQtd(qt)}</span></div>
    ${f.b3 ? `<div class="fc-row"><span class="fc-lbl">Cotação B3</span><span class="fc-val">${fmtCota(f.b3.fech_ini)} \u2192 ${fmtCota(f.b3.fech_fim)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Rendimentos/cota</span><span class="fc-val">${fmtCota(f.b3.rend_por_cota)}</span></div>`
    : `<div class="fc-row"><span class="fc-lbl">Cota inicial</span><span class="fc-val">${fmtCota(f.cota_ini)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Cota atual</span><span class="fc-val">${fmtCota(f.cota_fim)}</span></div>`}
    <div class="fc-row"><span class="fc-lbl">Patrimonio inicial</span><span class="fc-val">${fmtBRL(f.patrim_ini)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Patrimonio atual</span><span class="fc-val" style="color:${f.color}">${fmtBRL(f.patrim_fim)}</span></div>
    ${f.b3 ? `<div class="fc-row"><span class="fc-lbl">Var. da cotação</span><span class="fc-val ${f.b3.rent_preco>=0?'pos':'neg'}">${fmtPct(f.b3.rent_preco)} \u00b7 ${f.b3.valoriz_rs>=0?'+':''}${fmtBRL(f.b3.valoriz_rs)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Rendimentos</span><span class="fc-val pos">${fmtPct(f.b3.rent_div)} \u00b7 +${fmtBRL(f.b3.rend_rs)}</span></div>` : ''}
    ${f.resg_total>0?`<div class="fc-row"><span class="fc-lbl">Resgates</span><span class="fc-val neg">\u2212${fmtBRL(f.resg_total)}</span></div>`:''}
    ${f.capt_total>0?`<div class="fc-row"><span class="fc-lbl">Aportes</span><span class="fc-val pos">+${fmtBRL(f.capt_total)}</span></div>`:''}
    ${f.cc_total>0?`<div class="fc-row"><span class="fc-lbl">Come-cotas (IR)</span><span class="fc-val neg">\u2212${fmtBRL(f.cc_total)}</span></div>`:''}
    <div class="fc-row"><span class="fc-lbl">Resultado</span><span class="fc-val ${pc}">${f.ganho>=0?'+':''}${fmtBRL(f.ganho)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Periodo</span><span class="fc-val">${f.dt_ini} \u2192 ${f.dt_fim}</span></div>`;
  card.onclick=()=>toggleDet(i,card);
  document.getElementById('fundosGrid').appendChild(card);
});

// Cards dos grupos virtuais
GRUPOS.forEach((g,gi) => {
  const pc = g.rent>=0?'pos':'neg';
  const card = document.createElement('div');
  card.className = 'fc';
  card.style.borderColor = g.color+'88';
  card.style.borderStyle = 'dashed';
  card.innerHTML = `
    <div class="fc-top">
      <div>
        <div class="fc-nome">${g.nome} <span style="font-size:9px;background:${g.color}22;color:${g.color};border-radius:3px;padding:2px 6px">GRUPO</span></div>
        <div class="fc-cnpj">Consolidado · apenas visualização</div>
      </div>
      <div class="badge ${pc}" style="background:${g.color}22;color:${g.color}">${fmtPct(g.rent)}</div>
    </div>
    <div class="fc-row"><span class="fc-lbl">Patrimônio inicial</span><span class="fc-val">${fmtBRL(g.patrim_ini)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Patrimônio atual</span><span class="fc-val" style="color:${g.color}">${fmtBRL(g.patrim_fim)}</span></div>
    ${g.resg_total>0?`<div class="fc-row"><span class="fc-lbl">Resgates</span><span class="fc-val neg">\u2212${fmtBRL(g.resg_total)}</span></div>`:''}
    ${g.capt_total>0?`<div class="fc-row"><span class="fc-lbl">Aportes</span><span class="fc-val pos">+${fmtBRL(g.capt_total)}</span></div>`:''}
    ${g.cc_total>0?`<div class="fc-row"><span class="fc-lbl">Come-cotas (IR)</span><span class="fc-val neg">\u2212${fmtBRL(g.cc_total)}</span></div>`:''}
    <div class="fc-row"><span class="fc-lbl">Resultado</span><span class="fc-val ${pc}">${g.ganho>=0?'+':''}${fmtBRL(g.ganho)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Rentabilidade</span><span class="fc-val ${pc}">${fmtPct(g.rent)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Período</span><span class="fc-val">${g.dt_ini} \u2192 ${g.dt_fim}</span></div>`;
  card.onclick = () => {
    document.querySelectorAll('.fc').forEach(c=>c.classList.remove('active'));
    const box = document.getElementById('detailBox');
    if(activeIdx==='g'+gi){activeIdx=null;box.classList.remove('show');return;}
    activeIdx='g'+gi; card.classList.add('active');
    renderGrupoDet(g); box.classList.add('show');
    box.scrollIntoView({behavior:'smooth',block:'nearest'});
  };
  document.getElementById('fundosGrid').appendChild(card);
});

function renderGrupoDet(g) {
  document.getElementById('detTitle').innerHTML = g.nome + ' <span style="font-size:9px;background:'+g.color+'22;color:'+g.color+';border-radius:3px;padding:2px 6px">GRUPO</span>';
  document.getElementById('detSub').textContent = 'Consolidado · apenas visualização · ' + g.dt_ini + ' \u2192 ' + g.dt_fim;
  const labels = g.historico.map(h=>h.dt.slice(5));
  const data   = g.historico.map(h=>h.rent_acum);
  if(detChart) detChart.destroy();
  detChart = new Chart(document.getElementById('detChart'),{
    type:'line',
    data:{labels,datasets:[{label:g.nome,data,borderColor:g.color,backgroundColor:g.color+'18',fill:true,borderWidth:2,pointRadius:0,tension:0.1}]},
    options:{responsive:true,maintainAspectRatio:false,
      plugins:{legend:{display:false}},
      scales:{
        x:{ticks:{autoSkip:true,maxTicksLimit:10,color:'#8892a8',font:{size:10}},grid:{color:'rgba(255,255,255,0.04)'}},
        y:{ticks:{color:'#8892a8',font:{size:10}},grid:{color:'rgba(255,255,255,0.04)'}},
      },
    },
  });
  const pc=g.rent>=0?'pos':'neg';
  const metaG = [
    {lbl:'Composição',         val: g.nome_curto==='Lagunna + EVEREST'?'Lagunna_78 + EVEREST':'Neblina_78 + Neblina_Equity_78'},
    {lbl:'Apenas visualização',val:'Não entra no total da carteira'},
    {lbl:'Patrimônio inicial', val:fmtBRL(g.patrim_ini)},
    {lbl:'Patrimônio atual',   val:fmtBRL(g.patrim_fim)},
  ];
  if(g.resg_total>0) metaG.push({lbl:'Resgates', val:'\u2212'+fmtBRL(g.resg_total), cls:'neg'});
  if(g.capt_total>0) metaG.push({lbl:'Aportes',  val:'+'+fmtBRL(g.capt_total), cls:'pos'});
  if(g.cc_total>0) metaG.push({lbl:'Come-cotas (IR)', val:'\u2212'+fmtBRL(g.cc_total), cls:'neg'});
  metaG.push(
    {lbl:'Resultado R$',       val:(g.ganho>=0?'+':'')+fmtBRL(g.ganho), cls:pc},
    {lbl:'Rentabilidade',      val:fmtPct(g.rent), cls:pc},
    {lbl:'Período',            val:g.dt_ini+' \u2192 '+g.dt_fim},
  );
  document.getElementById('detMeta').innerHTML=metaG.map(m=>`<div class="mbox"><div class="mlbl">${m.lbl}</div><div class="mval ${m.cls||''}">${m.val}</div></div>`).join('');
}

// Card RF CDI — mesmo formato dos cards de fundos reais
(function(){
  const rfIni = RF[0], rfUlt = RF[RF.length-1];
  const pc = TOTAIS.rf_rent>=0?'pos':'neg';
  const card = document.createElement('div');
  card.className = 'fc';
  card.style.borderColor = TOTAIS.cdi_color+'88';
  card.innerHTML = `
    <div class="fc-top">
      <div><div class="fc-nome">RF CDI</div><div class="fc-cnpj">Aplicação privada · 100% CDI</div></div>
      <div class="badge ${pc}" style="background:${TOTAIS.cdi_color}22;color:${TOTAIS.cdi_color}">${fmtPct(TOTAIS.rf_rent)}</div>
    </div>
    <div class="fc-row"><span class="fc-lbl">Cotas atuais</span><span class="fc-val">${fmtQtd(rfUlt.cotas_qt)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Cota inicial</span><span class="fc-val">${fmtCota(rfIni.cota)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Cota atual</span><span class="fc-val">${fmtCota(rfUlt.cota)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Patrimonio inicial</span><span class="fc-val">${fmtBRL(TOTAIS.rf_ini)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Patrimonio atual</span><span class="fc-val" style="color:${TOTAIS.cdi_color}">${fmtBRL(TOTAIS.rf_fim)}</span></div>
    ${TOTAIS.rf_resg>0?`<div class="fc-row"><span class="fc-lbl">Saques</span><span class="fc-val neg">\u2212${fmtBRL(TOTAIS.rf_resg)}</span></div>`:''}
    ${TOTAIS.rf_capt>0?`<div class="fc-row"><span class="fc-lbl">Aportes</span><span class="fc-val pos">+${fmtBRL(TOTAIS.rf_capt)}</span></div>`:''}
    <div class="fc-row"><span class="fc-lbl">Resultado</span><span class="fc-val ${pc}">${TOTAIS.rf_ganho>=0?'+':''}${fmtBRL(TOTAIS.rf_ganho)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Período</span><span class="fc-val">${rfIni.dt} → ${rfUlt.dt}</span></div>`;
  card.onclick = () => {
    document.querySelectorAll('.fc').forEach(c=>c.classList.remove('active'));
    const box = document.getElementById('detailBox');
    if(activeIdx==='rf'){activeIdx=null;box.classList.remove('show');return;}
    activeIdx='rf'; card.classList.add('active');
    renderRFDet('cota'); box.classList.add('show');
    box.scrollIntoView({behavior:'smooth',block:'nearest'});
  };
  document.getElementById('fundosGrid').appendChild(card);
})();

function renderRFDet(tab){
  const rfIni = RF[0], rfUlt = RF[RF.length-1];
  document.getElementById('detTitle').textContent = 'RF CDI';
  document.getElementById('detSub').textContent = 'Aplicação privada · 100% CDI · ' + RF.length + ' dias úteis · ' + rfIni.dt + ' → ' + rfUlt.dt;
  const km={cota:'cota',rent:'rent_acum',patrim:'patrimonio',diario:'var_diaria'};
  const key=km[tab];
  const labels=RF.map(h=>h.dt.slice(5));
  const data=RF.map(h=>h[key]);
  if(detChart) detChart.destroy();
  detChart=new Chart(document.getElementById('detChart'),{
    type:'line',
    data:{labels,datasets:[{label:tab,data,borderColor:TOTAIS.cdi_color,backgroundColor:TOTAIS.cdi_color+'18',fill:true,borderWidth:2,pointRadius:0,tension:0.1}]},
    options:{responsive:true,maintainAspectRatio:false,
      plugins:{legend:{display:false}},
      scales:{
        x:{ticks:{autoSkip:true,maxTicksLimit:10,color:'#8892a8',font:{size:10}},grid:{color:'rgba(255,255,255,0.04)'}},
        y:{ticks:{color:'#8892a8',font:{size:10}},grid:{color:'rgba(255,255,255,0.04)'}},
      },
    },
  });
  const pc=TOTAIS.rf_rent>=0?'pos':'neg';
  const metaRF = [
    {lbl:'Composição',          val:'100% CDI'},
    {lbl:'Cotas atuais',        val:fmtQtd(rfUlt.cotas_qt)},
    {lbl:'Cota em '+rfIni.dt,   val:fmtCota(rfIni.cota)},
    {lbl:'Cota em '+rfUlt.dt,   val:fmtCota(rfUlt.cota)},
    {lbl:'Patrimônio inicial',  val:fmtBRL(TOTAIS.rf_ini)},
    {lbl:'Patrimônio atual',    val:fmtBRL(TOTAIS.rf_fim)},
    {lbl:'Saques no período',   val:(TOTAIS.rf_resg>0?'\u2212':'')+fmtBRL(TOTAIS.rf_resg), cls:TOTAIS.rf_resg>0?'neg':''},
    {lbl:'Aportes no período',  val:(TOTAIS.rf_capt>0?'+':'')+fmtBRL(TOTAIS.rf_capt), cls:TOTAIS.rf_capt>0?'pos':''},
    {lbl:'Resultado R$',        val:(TOTAIS.rf_ganho>=0?'+':'')+fmtBRL(TOTAIS.rf_ganho), cls:pc},
    {lbl:'Rentabilidade',       val:fmtPct(TOTAIS.rf_rent), cls:pc},
  ];
  document.getElementById('detMeta').innerHTML=metaRF.map(m=>`<div class="mbox"><div class="mlbl">${m.lbl}</div><div class="mval ${m.cls||''}">${m.val}</div></div>`).join('');
}

// Card Carteira Total
(function(){
  const T    = TOTAIS;
  const pc   = T.cart_rent>=0?'pos':'neg';
  const card = document.createElement('div');
  card.className = 'fc';
  card.style.borderColor = T.cart_color;
  card.innerHTML = `
    <div class="fc-top">
      <div><div class="fc-nome">Carteira Total</div><div class="fc-cnpj">Consolidado · todos os fundos + RF CDI</div></div>
      <div class="badge ${pc}" style="background:${T.cart_color}22;color:${T.cart_color}">${fmtPct(T.cart_rent)}</div>
    </div>
    <div class="fc-row"><span class="fc-lbl">Patrimonio inicial</span><span class="fc-val">${fmtBRL(T.ini)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Patrimonio atual</span><span class="fc-val" style="color:${T.cart_color}">${fmtBRL(T.fim)}</span></div>
    ${T.resg>0?`<div class="fc-row"><span class="fc-lbl">Resgates</span><span class="fc-val neg">\u2212${fmtBRL(T.resg)}</span></div>`:''}
    ${T.capt>0?`<div class="fc-row"><span class="fc-lbl">Aportes</span><span class="fc-val pos">+${fmtBRL(T.capt)}</span></div>`:''}
    ${T.cc>0?`<div class="fc-row"><span class="fc-lbl">Come-cotas (IR)</span><span class="fc-val neg">\u2212${fmtBRL(T.cc)}</span></div>`:''}
    <div class="fc-row"><span class="fc-lbl">Resultado</span><span class="fc-val ${pc}">${T.ganho>=0?'+':''}${fmtBRL(T.ganho)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Rentabilidade</span><span class="fc-val ${pc}">${fmtPct(T.cart_rent)}</span></div>
    <div class="fc-row"><span class="fc-lbl">Periodo</span><span class="fc-val">${T.dt_ini} \u2192 ${T.dt_fim}</span></div>`;
  card.onclick = () => {
    document.querySelectorAll('.fc').forEach(c=>c.classList.remove('active'));
    const box = document.getElementById('detailBox');
    if(activeIdx==='cart'){activeIdx=null;box.classList.remove('show');return;}
    activeIdx='cart'; card.classList.add('active');
    renderCartDet('rent');
    box.classList.add('show');
    box.scrollIntoView({behavior:'smooth',block:'nearest'});
  };
  document.getElementById('fundosGrid').appendChild(card);
})();

function renderCartDet(tab){
  document.getElementById('detTitle').textContent = 'Carteira Total \u2014 Consolidado';
  document.getElementById('detSub').textContent   = 'Todos os fundos + RF CDI \u00b7 ' + TOTAIS.dt_ini + ' \u2192 ' + TOTAIS.dt_fim;
  const key = tab==='rent'?'rent_acum': tab==='patrim'?'patrimonio':'var_diaria';
  const labels = CART.map(h=>h.dt.slice(5));
  const data   = CART.map(h=>h[key]);
  if(detChart) detChart.destroy();
  detChart = new Chart(document.getElementById('detChart'),{
    type:'line',
    data:{labels,datasets:[{label:'Carteira',data,borderColor:TOTAIS.cart_color,backgroundColor:TOTAIS.cart_color+'18',fill:true,borderWidth:2.5,pointRadius:0,tension:0.1}]},
    options:{responsive:true,maintainAspectRatio:false,
      plugins:{legend:{display:false}},
      scales:{
        x:{ticks:{autoSkip:true,maxTicksLimit:10,color:'#8892a8',font:{size:10}},grid:{color:'rgba(255,255,255,0.04)'}},
        y:{ticks:{color:'#8892a8',font:{size:10}},grid:{color:'rgba(255,255,255,0.04)'}},
      },
    },
  });
  const T=TOTAIS, pc=T.cart_rent>=0?'pos':'neg';
  const metaCart = [
    {lbl:'Composicao',        val:DADOS.length + ' fundos + RF CDI'},
    {lbl:'Patrimonio inicial',val:fmtBRL(T.ini)},
    {lbl:'Patrimonio atual',  val:fmtBRL(T.fim)},
  ];
  if(T.resg>0) metaCart.push({lbl:'Resgates no periodo', val:'\u2212'+fmtBRL(T.resg), cls:'neg'});
  if(T.capt>0) metaCart.push({lbl:'Aportes no periodo',  val:'+'+fmtBRL(T.capt), cls:'pos'});
  if(T.cc>0) metaCart.push({lbl:'Come-cotas (IR)', val:'\u2212'+fmtBRL(T.cc), cls:'neg'});
  if(T.cc>0) metaCart.push({lbl:'Base da rentabilidade', val:T.cc_modo==='neutro'?'Bruta (sem IR)':'Liquida de IR'});
  if(T.capt>0) metaCart.push({lbl:'Capital investido',   val:fmtBRL(T.invest)});
  metaCart.push(
    {lbl:'Resultado R$',      val:(T.ganho>=0?'+':'')+fmtBRL(T.ganho), cls:pc},
    {lbl:'Rentabilidade',     val:fmtPct(T.cart_rent), cls:pc},
    {lbl:'CDI no periodo',    val:fmtPct(T.rf_rent), cls:'pos'},
    {lbl:'Periodo',           val:T.dt_ini+' \u2192 '+T.dt_fim},
  );
  document.getElementById('detMeta').innerHTML=metaCart.map(m=>`<div class="mbox"><div class="mlbl">${m.lbl}</div><div class="mval ${m.cls||''}">${m.val}</div></div>`).join('');
}

function toggleDet(i,card){
  document.querySelectorAll('.fc').forEach(c=>c.classList.remove('active'));
  const box=document.getElementById('detailBox');
  if(activeIdx===i){activeIdx=null;box.classList.remove('show');return;}
  activeIdx=i; card.classList.add('active');
  renderDet(DADOS[i],'cota');
  box.classList.add('show');
  box.scrollIntoView({behavior:'smooth',block:'nearest'});
}

function renderDet(f,tab){
  dTab=tab;
  document.getElementById('detTitle').innerHTML = f.nome + (f.incorporado ? ` <span style="font-size:9px;background:#D85A3022;color:#D85A30;border-radius:3px;padding:2px 6px">ENCERRADO</span>` : '');
  document.getElementById('detSub').innerHTML = f.cnpj + ' \u00b7 ' + f.n_dias + ' dias uteis \u00b7 ' + f.dt_ini + ' \u2192 ' + f.dt_fim + (f.incorporado ? `<br><span style="color:#D85A30;font-size:10px">${f.incorporado}</span>` : '');
  const km={cota:'cota',rent:'rent_acum',patrim:'patrimonio',diario:'var_diaria'};
  const key=km[tab];
  const labels=f.historico.map(h=>h.dt.slice(5));
  const data=f.historico.map(h=>h[key]);
  if(detChart) detChart.destroy();
  detChart=new Chart(document.getElementById('detChart'),{
    type:'line',
    data:{labels,datasets:[{label:tab,data,borderColor:f.color,backgroundColor:f.color+'18',fill:true,borderWidth:2,pointRadius:0,tension:0.1}]},
    options:{responsive:true,maintainAspectRatio:false,
      plugins:{legend:{display:false}},
      scales:{
        x:{ticks:{autoSkip:true,maxTicksLimit:10,color:'#8892a8',font:{size:10}},grid:{color:'rgba(255,255,255,0.04)'}},
        y:{ticks:{color:'#8892a8',font:{size:10}},grid:{color:'rgba(255,255,255,0.04)'}},
      },
    },
  });
  const qt=f.historico[f.historico.length-1].cotas_qt;
  const pc=f.rent>=0?'pos':'neg';
  const metaF = [
    {lbl:'CNPJ',              val:f.cnpj},
    {lbl:'Cotas atuais',      val:fmtQtd(qt)},
    {lbl:'Cota em '+f.dt_ini, val:fmtCota(f.cota_ini)},
    {lbl:'Cota em '+f.dt_fim, val:fmtCota(f.cota_fim)},
    {lbl:'Patrimonio inicial', val:fmtBRL(f.patrim_ini)},
    {lbl:'Patrimonio atual',   val:fmtBRL(f.patrim_fim)},
  ];
  if(f.resg_total>0) metaF.push({lbl:'Resgates', val:'\u2212'+fmtBRL(f.resg_total), cls:'neg'});
  if(f.capt_total>0) metaF.push({lbl:'Aportes',  val:'+'+fmtBRL(f.capt_total), cls:'pos'});
  if(f.cc_total>0) metaF.push({lbl:'Come-cotas (IR)', val:'\u2212'+fmtBRL(f.cc_total), cls:'neg'});
  if(f.b3){
    const b=f.b3;
    metaF.splice(2,2,
      {lbl:'Cotação B3 em '+b.dt_base, val:fmtCota(b.fech_ini)},
      {lbl:'Cotação B3 em '+f.dt_fim,  val:fmtCota(b.fech_fim)});
    metaF.push(
      {lbl:'Variação da cotação', val:fmtPct(b.rent_preco)+' \u00b7 '+(b.valoriz_rs>=0?'+':'')+fmtBRL(b.valoriz_rs), cls:b.rent_preco>=0?'pos':'neg'},
      {lbl:'Rendimentos ('+b.rendimentos.length+'x)', val:fmtPct(b.rent_div)+' \u00b7 +'+fmtBRL(b.rend_rs), cls:'pos'},
      {lbl:'Rendimentos por cota', val:'R$ '+b.rend_por_cota.toFixed(4)});
  }
  metaF.push(
    {lbl:'Resultado R$',       val:(f.ganho>=0?'+':'')+fmtBRL(f.ganho), cls:pc},
    {lbl:f.b3?'Rentabilidade total':'Rentabilidade', val:fmtPct(f.rent), cls:pc},
  );
  let html=metaF.map(m=>`<div class="mbox"><div class="mlbl">${m.lbl}</div><div class="mval ${m.cls||''}">${m.val}</div></div>`).join('');
  if(f.b3 && f.b3.rendimentos.length){
    const br=d=>d.slice(8,10)+'/'+d.slice(5,7)+'/'+d.slice(0,4);
    html+=`<div style="grid-column:1/-1;margin-top:6px;font-size:11px">
      <div class="mlbl" style="margin-bottom:4px">Rendimentos recebidos no período</div>
      <table style="width:100%;border-collapse:collapse;font-family:'IBM Plex Mono',monospace">
        <tr style="color:#8892a8"><td>Data-com</td><td>Data-ex</td><td style="text-align:right">R$/cota</td><td style="text-align:right">Total</td></tr>
        ${f.b3.rendimentos.slice().reverse().map(r=>`<tr style="border-top:1px solid rgba(255,255,255,0.06)"><td>${br(r.data_com)}</td><td>${br(r.data_ex)}</td><td style="text-align:right">${r.por_cota.toFixed(4)}</td><td style="text-align:right" class="pos">+${fmtBRL(r.valor)}</td></tr>`).join('')}
      </table></div>`;
  }
  document.getElementById('detMeta').innerHTML=html;
}

function setDTab(tab){
  document.querySelectorAll('#detailBox .tab-row .tab').forEach((b,i)=>{
    b.classList.toggle('active',['cota','rent','patrim','diario'][i]===tab);
  });
  if(activeIdx==='cart') renderCartDet(tab);
  else if(activeIdx==='rf') renderRFDet(tab);
  else if(activeIdx!==null) renderDet(DADOS[activeIdx],tab);
}

// ── RESGATES E APORTES ────────────────────────────────────────────────────────
(function(){
  document.getElementById('movsSection').style.display = 'block';
  const ext = MOVS.filter(m=>!m.interno);
  const nR = ext.filter(m=>m.tipo==='resgate').length;
  const nA = ext.filter(m=>m.tipo==='aporte').length;
  document.getElementById('lblMovsTot').textContent = ext.length
    ? [ nR ? nR+' resgate(s) \u00b7 '+fmtBRL(TOTAIS.resg) : '',
        nA ? nA+' aporte(s) \u00b7 '+fmtBRL(TOTAIS.capt) : '' ].filter(Boolean).join('  \u00b7  ')
    : 'nenhum resgate ou aporte no periodo';

  const linhas = MOVS.slice().reverse().map(m=>{
    const neg = m.imposto ? true : (m.interno ? (m.sinal < 0) : (m.tipo==='resgate'));
    const cor = m.imposto ? '#7F77DD' : (m.interno ? '#8892a8' : (neg ? '#D85A30' : '#1D9E75'));
    const cls = m.interno ? '' : (neg ? 'neg' : 'pos');
    return `<div style="display:flex;align-items:center;gap:12px;padding:9px 0;border-bottom:1px solid #1a2035${m.interno?';opacity:.6':''}">
      <span style="width:8px;height:8px;border-radius:50%;background:${cor};flex-shrink:0"></span>
      <span style="font-family:'IBM Plex Mono',monospace;font-size:11px;color:#8892a8;min-width:88px">${m.dt}</span>
      <span style="display:flex;align-items:center;gap:6px;flex:1;font-size:12px">
        <span style="width:9px;height:9px;border-radius:2px;background:${m.color};flex-shrink:0"></span>${m.fundo}
      </span>
      <span style="font-size:10px;color:#8892a8;text-transform:uppercase;letter-spacing:.06em;font-family:'IBM Plex Mono',monospace">${m.tipo}${m.interno?' (interna)':''}${m.imposto?(TOTAIS.cc_modo==='neutro'?' (fora da rent.)':' (custo)'):''}</span>
      <span class="${cls}" style="font-family:'IBM Plex Mono',monospace;font-size:13px;font-weight:600;min-width:120px;text-align:right${m.interno?';color:#8892a8':''}">${neg?'\u2212':'+'}${fmtBRL(m.valor)}</span>
    </div>`;
  }).join('');

  const vazio = `<div style="padding:18px 0;font-size:12px;color:#8892a8;line-height:1.7">
      Nenhum resgate ou aporte registrado pela CVM entre ${TOTAIS.dt_ini} e ${TOTAIS.dt_fim}.<br>
      A leitura das colunas <span style="font-family:'IBM Plex Mono',monospace">CAPTC_DIA</span> e
      <span style="font-family:'IBM Plex Mono',monospace">RESG_DIA</span> do Informe Diario esta ativa \u2014
      assim que houver movimentacao, ela aparece aqui automaticamente.
    </div>`;

  const rodape = `<div style="display:flex;justify-content:space-between;align-items:baseline;padding-top:12px;font-size:11px;color:#8892a8;gap:16px">
      <span>Resgates nao contam como prejuizo: saem da base de calculo da rentabilidade. Transferencias internas entre os seus fundos nao entram no total.</span>
      <span style="font-family:'IBM Plex Mono',monospace;white-space:nowrap">Liquido: <span class="${(TOTAIS.capt-TOTAIS.resg)>=0?'pos':'neg'}" style="font-size:13px;font-weight:600">${(TOTAIS.capt-TOTAIS.resg)>=0?'+':'\u2212'}${fmtBRL(Math.abs(TOTAIS.capt-TOTAIS.resg))}</span></span>
    </div>`;

  document.getElementById('movsBox').innerHTML = (MOVS.length ? linhas : vazio) + rodape;
})();

// ── PIZZA ─────────────────────────────────────────────────────────────────────
(function(){
  const dadosAtivos = DADOS.filter(f => !f.encerrado);
  const ultimaDt = TOTAIS.dt_fim;

  function patrimNaData(f, dt) {
    const h = f.historico.slice().reverse().find(x => x.dt <= dt);
    return h ? h.patrimonio : 0;
  }

  const rfNaData = RF.slice().reverse().find(x => x.dt <= ultimaDt);
  const rfVal = rfNaData ? rfNaData.patrimonio : RF[RF.length-1].patrimonio;

  const labels=[...dadosAtivos.map(f=>f.nome_curto),'RF CDI'];
  const vals=[...dadosAtivos.map(f=>patrimNaData(f, ultimaDt)), rfVal];
  const cores=[...dadosAtivos.map(f=>f.color),TOTAIS.cdi_color];
  const total=vals.reduce((s,v)=>s+v,0);
  const rents=[...dadosAtivos.map(f=>f.rent),TOTAIS.rf_rent];

  document.getElementById('lblDataComp').textContent = ultimaDt;

  new Chart(document.getElementById('pieChart'),{
    type:'doughnut',
    data:{labels,datasets:[{data:vals.map(v=>+v.toFixed(2)),backgroundColor:cores,borderWidth:1,borderColor:'rgba(255,255,255,0.08)'}]},
    options:{responsive:true,maintainAspectRatio:false,cutout:'62%',
      plugins:{legend:{display:false},tooltip:{callbacks:{label:ctx=>`  ${ctx.label}: ${fmtBRL(ctx.parsed)}`}}},
    },
  });

  document.getElementById('pieInfo').innerHTML = vals.map((v,i)=>{
    const pct=(v/total*100).toFixed(1);
    const cls=rents[i]>=0?'pos':'neg';
    return `<div class="pie-row">
      <span style="width:10px;height:10px;border-radius:2px;background:${cores[i]};flex-shrink:0"></span>
      <div>
        <div style="font-size:11px;color:#8892a8">${labels[i]}</div>
        <div style="font-size:13px;font-weight:600">${fmtBRL(v)} <span style="font-size:10px;color:#8892a8">(${pct}%)</span></div>
        <div class="${cls}" style="font-size:11px;font-family:'IBM Plex Mono',monospace">${fmtPct(rents[i])}</div>
      </div>
    </div>`;
  }).join('') + `
    <div style="border-top:1px solid #1a2035;margin-top:8px;padding-top:10px;display:flex;align-items:center;gap:10px">
      <span style="width:10px;height:10px;border-radius:50%;background:#dde2f0;flex-shrink:0"></span>
      <div>
        <div style="font-size:11px;color:#8892a8">Total da Carteira</div>
        <div style="font-size:15px;font-weight:700;color:#dde2f0">${fmtBRL(total)}</div>
        <div style="font-size:10px;color:#8892a8;font-family:'IBM Plex Mono',monospace">em ${ultimaDt}</div>
      </div>
    </div>
    <div style="border-top:1px solid #1a2035;margin-top:8px;padding-top:8px">
      <div style="font-size:10px;color:#8892a8;text-transform:uppercase;letter-spacing:.08em;margin-bottom:8px;font-family:'IBM Plex Mono',monospace">Grupos · apenas visualização</div>
      ${GRUPOS.map(g=>{
        const pc=g.rent>=0?'pos':'neg';
        return `<div class="pie-row" style="margin-bottom:6px">
          <span style="width:10px;height:10px;border-radius:2px;background:${g.color};opacity:0.7;flex-shrink:0"></span>
          <div>
            <div style="font-size:11px;color:#8892a8">${g.nome}</div>
            <div style="font-size:13px;font-weight:600">${fmtBRL(g.patrim_fim)}</div>
            <div class="${pc}" style="font-size:11px;font-family:'IBM Plex Mono',monospace">${fmtPct(g.rent)}</div>
          </div>
        </div>`;
      }).join('')}
    </div>`;
})();
</script>
</body>
</html>"""

saida = os.path.join(os.getcwd(), "output", "index.html")
with open(saida, "w", encoding="utf-8") as out:
    out.write(HTML)

# Fechamento do ano: o dashboard do ano seguinte parte daqui (saldo da RF CDI)
_fech_saida = os.path.join(os.getcwd(), "output", f"fechamento_{ANO}.json")
with open(_fech_saida, "w", encoding="utf-8") as out:
    json.dump({"ano": ANO, "dt_fim": ultima_dt,
               "rf_fim": rf_fim, "rf_dt_fim": rf_hist[-1]["dt"] if rf_hist else dt_base},
              out, ensure_ascii=False, indent=1)
print(f"Fechamento salvo: {_fech_saida}")

print(f"\nDashboard gerado: {saida}")
print("Abrindo no browser...\n")
print("HTML gerado com sucesso")
print("Concluido")
