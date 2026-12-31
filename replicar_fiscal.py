# replicar_fiscal.py
# Nuestro pronóstico del RESULTADO PRIMARIO del Sector Público Nacional como lo pide el REM: año calendario, miles de
# millones de $ (año en curso y siguiente).
# Fuente del dato: IMIG (Informe Mensual de Ingresos y Gastos del SPN, base caja; Secretaría de Hacienda vía datos.gob.ar,
# dataset 452.3). Cada versión distinta del CSV se guarda en datos\copias\imig\.
# Información en el relevamiento de fin del mes t: meses hasta t-1 (el IMIG del mes m sale a mediados de m+1).
# Método (sin REM): resultado = conocido del año + Σ meses que faltan de (ingresos − gastos primarios), cada uno igual al
# mismo mes del año anterior × (1 + g), con g = crecimiento interanual de los últimos 6 meses conocidos (por separado
# para ingresos y gastos). Año siguiente: los 12 meses del año en curso (pronosticados) × (1 + g).
#   I-fiscal (PUBLICADO, desde el 30-oct-2026, OK de Marcos) = "partidas", sin meta: cada mes que falta = mismo mes del año
#                anterior × crecimiento de su base. IVA, Ganancias, Débitos y créditos y resto de ingresos: (1 + inflación
#                interanual) × (1 + PIB real del año); Seguridad social: (1 + inflación interanual); Derechos de exportación:
#                tipo de cambio / el de un año antes; gasto indexado (jubilaciones, asignaciones, pensiones): IPC(m−2)/IPC(m−14);
#                resto del gasto: (1 + inflación interanual). Insumos macro = medianas del último REM (meses + anual).
#                Prueba en probar_fiscal_partidas.py. Lo de abajo (con meta) queda como backtest y referencia.
#   I con meta : (18 al 30-oct-2026) mezcla de la META oficial vigente (datos\metas_fiscales.csv: Presupuesto / FMI /
#                anuncios, con la fecha en que se conoció) y la proyección "I sin meta", pesando la meta por la parte
#                del año que falta: I = k/12·(I sin meta) + (1 − k/12)·meta, con k = meses ya publicados del año.
#                Sin meta conocida (p. ej. el año siguiente antes del Presupuesto de septiembre), I = I sin meta.
#   I sin meta : g = inflación interanual del último IPC para ingresos y gastos (crecen con los precios).
#   I g6       : g propio de ingresos y de gastos (últimos 6 meses). Inestable: el resultado es una diferencia chica entre
#                dos flujos grandes (en 2025 erraba 1,5% del PIB); queda para comparar.
#   A-fiscal   : regresión robusta del REM (en % del PIB) sobre I sin meta, I g6, lo conocido del año y la meta
#                (separada en meta·(1 − k/12) y meta·k/12).
# Errores en % del PIB del año (PIB nominal INDEC). Real = suma de los 12 meses del IMIG (versión actual).
# Salidas: datos\replica_fiscal.csv, datos\informe_fiscal.txt, datos\registro_fiscal.csv
import hashlib
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm

from backtest_rem import diebold_mariano

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

C = Path(__file__).resolve().parent / "datos"
URL = "https://infra.datos.gob.ar/catalog/sspm/dataset/452/distribution/452.3/download/imig-mensual.csv"
COPIAS = C / "copias" / "imig"
MIN = 24
K = 6


CORRIDA = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M")   # UNA sola hora por corrida (28-oct-2026: con la hora fila por fila,
# exportaciones e importaciones quedaron en 12:12 y 12:13 y el sello n.º 1 salió sin exportaciones)


def bajar_imig(L):
    COPIAS.mkdir(parents=True, exist_ok=True)
    try:
        datos = urllib.request.urlopen(urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"}), timeout=120).read()
        h = hashlib.md5(datos).hexdigest()[:8]
        if not any(hashlib.md5(p.read_bytes()).hexdigest()[:8] == h for p in COPIAS.glob("imig_*.csv")):
            (COPIAS / f"imig_{datetime.now():%Y%m%d}_{h}.csv").write_bytes(datos)
            L.append(f"IMIG: versión nueva guardada (imig_{datetime.now():%Y%m%d}_{h}.csv)")
    except Exception as e:
        L.append(f"AVISO F01: no se pudo bajar el IMIG ({type(e).__name__}); se usa la última copia guardada")
    ult = max(COPIAS.glob("imig_*.csv"), key=lambda p: p.stat().st_mtime)
    d = pd.read_csv(ult)
    d.index = pd.PeriodIndex(pd.to_datetime(d["indice_tiempo"]), freq="M")
    rp = d["resultado_primario"]
    cols_ing = list(d.columns[1:d.columns.get_loc("ingresos_capital") + 1])
    ing = d[cols_ing].sum(axis=1, min_count=1)
    gas = ing - rp                                           # gasto primario = ingresos − resultado primario
    return pd.DataFrame({"rp": rp, "ing": ing, "gas": gas}).dropna(), ult.name


def g_ia(s, ult, k=K):
    """Crecimiento interanual de los últimos k meses hasta 'ult' (suma contra suma de un año antes)."""
    a = s[(s.index > ult - k) & (s.index <= ult)]
    b = s[(s.index > ult - k - 12) & (s.index <= ult - 12)]
    return a.sum() / b.sum() - 1 if len(a) == k and len(b) == k and b.sum() > 0 else np.nan


def proyectar(M, t, g_ing, g_gas):
    """Resultado del año t.year y t.year+1 con meses conocidos hasta t-1 y el resto proyectado (en millones de $)."""
    ult = t - 1
    y = t.year
    meses = {}
    for m in pd.period_range(f"{y}-01", f"{y + 1}-12", freq="M"):
        if m <= ult and m in M.index:
            meses[m] = (M.loc[m, "ing"], M.loc[m, "gas"])
        else:
            base = meses.get(m - 12) or ((M.loc[m - 12, "ing"], M.loc[m - 12, "gas"]) if (m - 12) in M.index else None)
            if base is None:
                return {}
            meses[m] = (base[0] * (1 + g_ing), base[1] * (1 + g_gas))
    return {a: sum(i - g for m, (i, g) in meses.items() if m.year == a) for a in (y, y + 1)}


def meta_vigente(mt, t, a):
    """Meta de resultado primario (% del PIB) del año a conocida hasta el día 25 del mes t (NaN si no hay)."""
    q = mt[(mt["anio"] == a) & (mt["vigente_desde"] <= t.start_time + pd.Timedelta(days=24))]
    return q.sort_values("vigente_desde")["meta_pct_pib"].iloc[-1] if len(q) else np.nan


def huber(X, y, x0):
    Xc = np.column_stack([np.ones(len(X)), X])
    try:
        b = sm.RLM(y, Xc, M=sm.robust.norms.HuberT()).fit().params
    except Exception:
        b = np.linalg.lstsq(Xc, y, rcond=None)[0]
    return float(np.r_[1, x0] @ b)


IDX = ["jubilaciones_pensiones_contributivas", "asignacion_familiares_hijo", "pensiones_no_contributivas"]
ING_P = ["iva", "gan", "dyc", "ss", "dex", "resto_ing"]
GAS_P = ["idx", "resto_gas"]


def leer_partidas(archivo):
    """IMIG por partida (millones de $): 6 líneas de ingresos y 2 de gasto primario."""
    d = pd.read_csv(COPIAS / archivo)
    d.index = pd.PeriodIndex(pd.to_datetime(d["indice_tiempo"]), freq="M")
    ing = d[list(d.columns[1:d.columns.get_loc("ingresos_capital") + 1])].sum(axis=1)
    P = pd.DataFrame({"iva": d["iva_neto_reintegros"], "gan": d["ganancias"], "dyc": d["debitos_creditos"],
                      "ss": d["aportes_contribuciones_seguridad_social"], "dex": d["derechos_exportacion"]})
    P["resto_ing"] = ing - P.sum(axis=1)
    P["idx"] = d[IDX].sum(axis=1)
    P["resto_gas"] = ing - d["resultado_primario"] - P["idx"]
    return P.dropna()


def camino(real, ult, rem_mens, anual, es_tasa):
    """Serie mensual: real hasta ult; medianas mensuales del REM después; los meses sin dato se completan en forma geométrica
    para cerrar con el anual (IPC: variación dic/dic; tipo de cambio: promedio de diciembre)."""
    s = real[real.index <= ult].copy()
    for a in (ult.year, ult.year + 1, ult.year + 2):
        fin = pd.Period(f"{a}-12", "M")
        if fin <= ult:
            continue
        meses = pd.period_range(max(ult + 1, pd.Period(f"{a}-01", "M")), fin, freq="M")
        if es_tasa:
            dic0 = s.get(pd.Period(f"{a - 1}-12", "M"))
            conoc = [m for m in meses if m in rem_mens.index]
            fijo = np.prod([1 + rem_mens[m] / 100 for m in conoc])
            falta = [m for m in meses if m not in rem_mens.index]
            if a in anual.index and dic0 is not None and falta:
                ya = s[s.index.year == a]
                base = (ya.iloc[-1] / dic0) if len(ya) else 1.0
                rr = ((1 + anual[a] / 100) / (base * fijo)) ** (1 / len(falta)) - 1
            else:
                rr = rem_mens[conoc[-1]] / 100 if conoc else 0.02
            for m in meses:
                s[m] = s[m - 1] * (1 + (rem_mens[m] / 100 if m in rem_mens.index else rr))
        else:
            ancla = {m: v for m, v in rem_mens.items() if m in meses}
            if a in anual.index:
                ancla.setdefault(fin, anual[a])
            prev = s.index.max()
            for m in sorted(ancla):
                n = (m - prev).n
                g = (ancla[m] / s[prev]) ** (1 / n)
                for j in range(1, n + 1):
                    s[prev + j] = s[prev] * g ** j
                prev = m
            for m in meses:
                if m not in s.index:
                    s[m] = s[m - 1]
    return s.sort_index()


def proyectar_partidas(P, ipc_real, tc_real, q, t):
    """Resultado por partida, meses hasta t.year+1 (millones de $). q = filas del REM usadas como insumo macro."""
    ult = t - 1
    def rem(var, tipo):
        z = q[(q["variable_std"] == var) & (q["tipo_periodo"] == tipo)]
        if tipo == "fecha":
            return pd.Series(z["mediana"].values, index=pd.to_datetime(z["periodo_original"]).dt.to_period("M")).groupby(level=0).mean()
        z = z.assign(a=pd.to_numeric(z["periodo_original"], errors="coerce")).dropna(subset=["a"])
        return pd.Series(z["mediana"].values, index=z["a"].astype(int)).groupby(level=0).mean()
    ipc = camino(ipc_real, ult, rem("ipc_general", "fecha"), rem("ipc_general", "anio"), True)
    tc = camino(tc_real, ult, rem("tipo_cambio", "fecha"), rem("tipo_cambio", "anio"), False)
    gpib = rem("pib", "anio")
    M = P[P.index <= ult].copy()
    for m in pd.period_range(ult + 1, f"{t.year + 1}-12", freq="M"):
        b = M.loc[m - 12]
        pi = ipc[m] / ipc[m - 12]
        g = 1 + gpib.get(m.year, 0) / 100
        M.loc[m] = {"iva": b.iva * pi * g, "gan": b.gan * pi * g, "dyc": b.dyc * pi * g, "resto_ing": b.resto_ing * pi * g,
                    "ss": b.ss * pi, "dex": b.dex * tc[m] / tc[m - 12],
                    "idx": b.idx * ipc[m - 2] / ipc[m - 14], "resto_gas": b.resto_gas * pi}
    return M


def main():
    L = [f"=== NUESTRO PRONÓSTICO DEL RESULTADO PRIMARIO (SPN, año calendario) | {datetime.now():%Y-%m-%d %H:%M} ==="]
    M, archivo = bajar_imig(L)
    import datos_macro
    try:
        pib = datos_macro.pib_anual()["pib_nominal"]
        pib.index = pib.index.astype(int)
    except Exception as e:
        L.append(f"AVISO F02: no se pudo leer el PIB nominal ({type(e).__name__}); errores solo en miles de millones")
        pib = pd.Series(dtype=float)
    pe = pd.read_parquet(C / "precios_encadenada.parquet")      # IPCBA hasta 2018 + INDEC (para tener 2016-2017)
    ind = pd.Series(pe["indice"].values, index=pd.to_datetime(pe["mes"]).dt.to_period("M"))
    ipc_ia = (ind / ind.shift(12) - 1) * 100
    r = pd.read_parquet(C / "rem_normalizada.parquet")
    g = r[(r["variable_std"] == "resultado_primario") & (r["tipo_periodo"] == "anio")].copy()
    g["origen"] = pd.to_datetime(g["mes_relevamiento"]).dt.to_period("M")
    g["anio"] = pd.to_numeric(g["periodo_original"], errors="coerce")
    g = g.dropna(subset=["anio"]).groupby(["origen", "anio"]).agg(rem=("mediana", "mean"), p10=("percentil_10", "mean"),
                                                                  p90=("percentil_90", "mean"), p25=("percentil_25", "mean"), pmax=("maximo", "mean")).reset_index()
    mt = pd.read_csv(C / "metas_fiscales.csv", parse_dates=["vigente_desde"])
    real = M["rp"].groupby(M.index.year).agg(["sum", "count"])
    real = real.loc[real["count"] == 12, "sum"]
    # escala: PIB del año (si todavía no está, el último × crecimiento nominal de los ingresos)
    def escala(a):
        if a in pib.index and pd.notna(pib.get(a)):
            return pib[a]
        u = pib.dropna()
        if u.empty:
            return np.nan
        g12 = g_ia(M["ing"], M.index.max(), 12)
        return u.iloc[-1] * (1 + g12) ** (a - u.index[-1])
    filas = []
    for t in sorted(g["origen"].unique()):
        ult = t - 1
        if ult not in M.index:
            continue
        gi, gg = g_ia(M["ing"], ult), g_ia(M["gas"], ult)
        p = ipc_ia.get(ult, np.nan) / 100
        cam = {"I_sin_meta": proyectar(M, t, p, p), "I_g6": proyectar(M, t, gi, gg)}
        conocido = M.loc[(M.index.year == t.year) & (M.index <= ult), "rp"].sum()
        for _, x in g[g["origen"] == t].iterrows():
            a = int(x["anio"])
            esc = escala(a) / 100                               # 1% del PIB, en millones
            f = {"origen": t, "anio": a, "pos": a - t.year, "rem": x["rem"], "p10": x["p10"], "p90": x["p90"], "p25": x["p25"], "pmax": x["pmax"],
                 "real": real.get(a, np.nan) / 1000, "esc": esc / 1000, "conocido": conocido / 1000 if a == t.year else 0.0,
                 "g_ing": gi * 100, "g_gas": gg * 100, "meta_pib": meta_vigente(mt, t, a),
                 "k": (t.month - 1) if a == t.year else 0}
            for k, c in cam.items():
                f[k] = c.get(a, np.nan) / 1000                  # miles de millones
            filas.append(f)
    X = pd.DataFrame(filas)
    for c in ("rem", "p10", "p90", "p25", "pmax", "real", "I_sin_meta", "I_g6", "conocido"):
        X[c + "_pib"] = X[c] / X["esc"]
    w = X["k"] / 12
    X["I_pib"] = np.where(X["meta_pib"].notna(), w * X["I_sin_meta_pib"] + (1 - w) * X["meta_pib"], X["I_sin_meta_pib"])
    X["I"] = X["I_pib"] * X["esc"]
    X["mt_ini"] = (X["meta_pib"] * (1 - w)).fillna(0)
    X["mt_fin"] = (X["meta_pib"] * w).fillna(0)
    X["hay_meta"] = X["meta_pib"].notna().astype(float)
    COLS = ["I_sin_meta_pib", "I_g6_pib", "conocido_pib", "mt_ini", "mt_fin", "hay_meta"]
    X["A_pib"] = np.nan
    for pos, q in X.groupby("pos"):
        for i, row in q.iterrows():
            tr = q[q["origen"] < row["origen"]].dropna(subset=COLS + ["rem_pib"])
            if len(tr) >= MIN and row[COLS].notna().all():
                X.loc[i, "A_pib"] = huber(tr[COLS].values, tr["rem_pib"].values, row[COLS].values.astype(float))
    X["A"] = X["A_pib"] * X["esc"]
    X.to_csv(C / "replica_fiscal.csv", index=False, encoding="utf-8-sig", float_format="%.4f")

    L += [f"Dato: IMIG ({archivo}), último mes {M.index.max()}. Errores en puntos del PIB del año. Fuera de muestra, tiempo real.", ""]
    etq = {0: "año en curso", 1: "año siguiente"}
    for per, m in (("2016-2024", X["origen"] <= pd.Period("2024-12", "M")), ("2025-26", X["origen"] > pd.Period("2024-12", "M"))):
        q = X[m].dropna(subset=["A_pib"])
        L.append(f"== {per}")
        L.append(f"   {'':14}{'distancia al REM':>26} | {'error contra el dato real':>40} | {'dentro P25-máx':>16}")
        L.append(f"   {'':14}{'I':>8}{'sin meta':>9}{'A':>8}{'n':>5} | {'I':>8}{'sin meta':>9}{'A':>8}{'REM':>8}{'n':>5}{'p I-REM':>9} | {'I':>7}{'A':>7}")
        for pos in (0, 1):
            z = q[q["pos"] == pos]
            zr = z.dropna(subset=["real_pib"])
            if not len(z):
                continue
            d = lambda c, ref, zz: (zz[c + "_pib"] - zz[ref + "_pib"]).abs().mean() if c != "A" else (zz["A_pib"] - zz[ref + "_pib"]).abs().mean()
            try:
                p = diebold_mariano((zr.I_pib - zr.real_pib).values, (zr.rem_pib - zr.real_pib).values, 12) if len(zr) > 6 else np.nan
            except Exception:
                p = np.nan
            cob = lambda c: ((z[c] >= z.p25) & (z[c] <= z.pmax)).mean() * 100
            L.append(f"   {etq[pos]:14}{d('I', 'rem', z):8.2f}{d('I_sin_meta', 'rem', z):9.2f}{d('A', 'rem', z):8.2f}{len(z):5d} | "
                     f"{d('I', 'real', zr):8.2f}{d('I_sin_meta', 'real', zr):9.2f}{d('A', 'real', zr):8.2f}{d('rem', 'real', zr):8.2f}"
                     f"{len(zr):5d}{p:9.2f} | {cob('I'):6.0f}%{cob('A'):6.0f}%")
        L.append("")
    # por año: error del primer y último relevamiento del año en curso
    L.append("Año en curso, error contra el real (% PIB) según el mes del relevamiento (promedio de los años con dato):")
    z = X[(X["pos"] == 0)].dropna(subset=["real_pib"])
    if not len(z):
        L += ["   (sin PIB nominal: no se puede expresar el error en % del PIB)", ""]
    else:
        z["mes"] = [o.month for o in z["origen"]]
        t_ = z.groupby("mes").apply(lambda q: pd.Series({"I": (q.I_pib - q.real_pib).abs().mean(), "REM": (q.rem_pib - q.real_pib).abs().mean(),
                                                        "n": len(q)}))
        L.append("   mes " + " ".join(f"{m:>6}" for m in t_.index))
        L.append("   I   " + " ".join(f"{v:6.2f}" for v in t_["I"]))
        L.append("   REM " + " ".join(f"{v:6.2f}" for v in t_["REM"]))
        L.append("")
        L.append("Error por año (año en curso, promedio de los relevamientos del año, % PIB; + = pronóstico mayor al real):")
        for a, q in z.groupby("anio"):
            L.append(f"   {a}: real {q.real_pib.iloc[0]:+.2f}% | I {(q.I_pib - q.real_pib).mean():+.2f} | REM {(q.rem_pib - q.real_pib).mean():+.2f}")
        L.append("")
    # hoy
    t = pd.Period(pd.Timestamp.today(), "M")
    ult = M.index.max()
    gi, gg = g_ia(M["ing"], ult), g_ia(M["gas"], ult)
    tt = ult + 1                                              # proyecta con lo publicado hasta hoy
    p = ipc_ia.get(ult, np.nan) / 100
    c_i = proyectar(M, tt, p, p)
    c_p = proyectar(M, tt, gi, gg)
    ra = g[g["origen"] == g["origen"].max()].set_index("anio")["rem"]
    # I-fiscal por partidas (desde el 30-oct-2026, OK de Marcos): insumos macro = medianas del último REM
    b = pd.read_parquet(C / "bcra_series_mensual.parquet")
    b = b[(b["serie"] == "tc_mayorista_a3500") & (b["dias"] >= 10)]
    tc_real = pd.Series(b["promedio"].values, index=pd.to_datetime(b["mes"]).dt.to_period("M"))
    r["origen"] = pd.to_datetime(r["mes_relevamiento"]).dt.to_period("M")
    q_rem = r[r["origen"] == r["origen"].max()]
    Mp = proyectar_partidas(leer_partidas(archivo), ind, tc_real, q_rem, tt)
    L.append(f"PRONÓSTICO DE HOY (IMIG hasta {ult}; ingresos {gi * 100:+.1f}% y gastos {gg * 100:+.1f}% interanual, últimos {K} meses; IPC {p * 100:.1f}% ia; "
             f"REM de referencia: {g['origen'].max()}):")
    L.append(f"   {'año':6}{'REM ant.':>10}{'I':>10}{'sin meta':>10}{'meta':>8}{'(% PIB) REM':>13}{'I':>8}   miles de millones de $")
    reg = []
    for a in sorted(c_i):
        esc = escala(a) / 100 / 1000
        mv = meta_vigente(mt, tt, a)                         # la meta conocida HOY (queda solo como referencia)
        sin_meta = c_i[a]
        z = Mp[Mp.index.year == a]
        c_i[a] = z[ING_P].sum().sum() - z[GAS_P].sum().sum()    # I = partidas (sin meta)
        L.append(f"   {a:<6}{ra.get(a, np.nan):10.0f}{c_i[a] / 1000:10.0f}{sin_meta / 1000:10.0f}{mv:8.2f}"
                 f"{ra.get(a, np.nan) / esc:13.2f}{c_i[a] / 1000 / esc:8.2f}")
        reg.append({"fecha_corrida": CORRIDA, "relevamiento": str(t), "imig_hasta": str(ult),
                    "anio": a, "I": c_i[a] / 1000, "I_sin_meta": sin_meta / 1000, "meta_pct_pib": mv, "rem_anterior": ra.get(a, np.nan)})
    # el último relevamiento del backtest muestra el pronóstico publicado (partidas), no el modelo con meta (30-oct-2026, Marcos)
    ul = X["origen"] == X["origen"].max()
    for a in c_i:
        X.loc[ul & (X["anio"] == a), "I"] = c_i[a] / 1000
    X.loc[ul, "I_pib"] = X.loc[ul, "I"] / X.loc[ul, "esc"]
    X.to_csv(C / "replica_fiscal.csv", index=False, encoding="utf-8-sig", float_format="%.4f")
    NOM = {"iva": "IVA", "gan": "Ganancias", "dyc": "Débitos y créditos", "ss": "Seguridad social", "dex": "Derechos de exportación",
           "resto_ing": "Resto de ingresos", "ING": "INGRESOS TOTALES", "idx": "Gasto indexado (jubil., AUH, pensiones)",
           "resto_gas": "Resto del gasto primario", "GAS": "GASTO PRIMARIO", "RES": "RESULTADO PRIMARIO"}
    anios = [ult.year - 1] + sorted(c_i)
    est = pd.DataFrame({a: Mp[Mp.index.year == a].sum() for a in anios}) / 1000
    est.loc["ING"] = est.loc[ING_P].sum()
    est.loc["GAS"] = est.loc[GAS_P].sum()
    est.loc["RES"] = est.loc["ING"] - est.loc["GAS"]
    L += ["", f"ESTADO DE RESULTADOS (miles de millones de $ | % del PIB; {ult.year - 1} real, {ult.year} real hasta {ult} + proyección)",
          f"   {'':42}" + "".join(f"{a:>20}" for a in anios)]
    for c in ING_P + ["ING"] + GAS_P + ["GAS", "RES"]:
        L.append(f"   {NOM[c]:42}" + "".join(f"{est.loc[c, a]:12,.0f}{est.loc[c, a] / (escala(a) / 100 / 1000):7.2f}%" for a in anios))
    pr = C / "registro_fiscal.csv"
    nuevo = pd.DataFrame(reg)
    if pr.exists():                                       # control: no mezclar columnas distintas bajo un mismo encabezado
        cab = pd.read_csv(pr, nrows=0, encoding="utf-8-sig").columns.tolist()
        if cab != nuevo.columns.tolist():
            pr = C / f"registro_fiscal_{datetime.now():%Y%m%d}.csv"
            L.append(f"AVISO F03: cambiaron las columnas del registro; esta corrida se guarda en {pr.name}")
    nuevo.to_csv(pr, mode="a", header=not pr.exists(), index=False, encoding="utf-8-sig", float_format="%.1f")
    dato = dato_anual_nuevo(M)
    L += [""] + dato if dato else []
    avisos = [x for x in L if x.startswith(("AVISO", "DATO NUEVO"))]
    L.append("ALERTAS: " + ("; ".join(avisos) if avisos else "ninguna. Todo en orden."))
    texto = "\n".join(L)
    print(texto)
    (C / "informe_fiscal.txt").write_text(texto, encoding="utf-8")
    if dato:
        sys.exit(1)       # "CON ALERTAS" en el resumen diario: es el recordatorio


def dato_anual_nuevo(M):
    """RECORDATORIO (31-dic-2026, Marcos: "armate un recordatorio para saber cómo nos fue vs el REM apenas salga el dato").
    Mientras el último mes del IMIG sea diciembre (hasta que salga enero, ~1 mes), compara el resultado primario real del
    año con nuestro pronóstico de diciembre (el sellado; si no hay sello, el último registrado) y con la mediana del REM de
    diciembre (si no está, la del último REM anterior). Sale con código 1 para que el resumen diario lo muestre."""
    ult = M.index.max()
    if ult.month != 12:
        return []
    y, rel = ult.year, f"{ult.year}-12"
    real = M.loc[M.index.year == y, "rp"].sum() / 1000
    nuestro, origen = np.nan, ""
    try:
        reg = pd.read_csv(C / "sellos" / "registro_sellos.csv", encoding="utf-8-sig", dtype=str).fillna("")
        s = reg[reg["relevamiento"] == rel]
        if len(s):
            d = pd.read_csv(C / "sellos" / rel / s.iloc[-1]["csv"], encoding="utf-8-sig", dtype={"periodo": str})
            x = d[(d["variable"] == "Resultado primario (SPN)") & (d["periodo"].str[:4] == str(y))]
            if len(x):
                nuestro, origen = float(x["datos_con_metodo"].iloc[0]), f"sellado n.º {s.iloc[-1]['n']}"
    except Exception:
        pass
    if np.isnan(nuestro):
        rf = pd.read_csv(C / "registro_fiscal.csv", encoding="utf-8-sig")
        rf = rf[(rf["relevamiento"] == rel) & (rf["anio"] == y)]
        if len(rf):
            nuestro, origen = float(rf["I"].iloc[-1]), "último registrado, sin sello"
    r = pd.read_parquet(C / "rem_normalizada.parquet")
    r = r[(r["variable_std"] == "resultado_primario") & (r["tipo_periodo"] == "anio")
          & (pd.to_numeric(r["periodo_original"], errors="coerce") == y)].copy()
    r["rel"] = pd.to_datetime(r["mes_relevamiento"]).dt.to_period("M")
    r = r[r["rel"] <= pd.Period(rel, "M")].sort_values("rel")
    if not len(r):
        return []
    x = r.iloc[-1]
    rem, p25, pmax, rel_rem = x["mediana"], x["percentil_25"], x["maximo"], str(x["rel"])
    gana = ("sin pronóstico nuestro para comparar" if np.isnan(nuestro)
            else "NOSOTROS" if abs(nuestro - real) < abs(rem - real) else "EL REM")
    return [f"DATO NUEVO F04: salió el resultado primario de {y} (IMIG hasta {ult}): {real:,.0f} miles de millones de $",
            f"   Nuestro pronóstico ({rel}, {origen}): {nuestro:,.0f} | error {nuestro - real:+,.0f} ({(nuestro / real - 1) * 100:+.1f}%)",
            f"   REM {rel_rem} (mediana): {rem:,.0f} | error {rem - real:+,.0f} ({(rem / real - 1) * 100:+.1f}%) | P25-máx {p25:,.0f}-{pmax:,.0f}",
            f"   Más cerca del dato: {gana}. Qué hacer: revisarlo con Claude (y, si corresponde, publicar la comparación)."]


if __name__ == "__main__":
    main()
