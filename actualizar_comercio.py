# actualizar_comercio.py
# EXPORTACIONES e IMPORTACIONES mensuales (millones de USD), bajadas DIRECTO del INDEC (29-nov-2026, Marcos: "dale").
# Motivo: datos.gob.ar (74.3_IET_0_M_16 / 74.3_IIT_0_M_25) se atrasa; el 29-nov-2026 seguía en septiembre cuando el
# INDEC ya había publicado octubre (19-nov) y corregido septiembre.
#   1) baja la planilla "Balanza comercial argentina, total y variaciones porcentuales, mensual desde 1990"
#      (ftp/cuadros/economia/balanmensual.xls, hoja FOB-CIF) y guarda una copia en datos\copias\comercio\ cada vez que cambia
#   2) lee año, mes, exportaciones (FOB) e importaciones (CIF) → datos\comercio_indec.parquet
#      (columnas: mes, exportaciones, importaciones, provisorio)
#   3) controla:
#      C01 la planilla trae MENOS meses que lo guardado → no se pisa, queda lo anterior
#      C02 un mes ya guardado cambió más de 2% (el INDEC revisa los últimos meses: es aviso, se toma el nuevo)
#      C03 valor fuera de rango (< 100 o > 40.000 millones de USD)
#      C04 la planilla no se pudo leer o el formato cambió
#   Si la descarga falla, queda el archivo anterior (no se borra nada).
# replicar_comercio.py usa este archivo por encima de datos.gob.ar (el INDEC manda donde hay dato).
# Uso: py -3.13 actualizar_comercio.py [--aviso]
# Código de salida: 0 = todo en orden | 1 = hay alertas | 2 = error
import argparse
import hashlib
import re
import sys
import urllib.request
import warnings
from datetime import datetime
from pathlib import Path

import pandas as pd

warnings.filterwarnings("ignore")
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

BASE = Path(__file__).resolve().parent
CARPETA = BASE / "datos"
COPIAS = CARPETA / "copias" / "comercio"
URL = "https://www.indec.gob.ar/ftp/cuadros/economia/balanmensual.xls"
SALIDA = CARPETA / "comercio_indec.parquet"
INFORME = CARPETA / "informe_comercio_indec.txt"
MESES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
         "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
REVISION = 2.0   # % a partir del cual se avisa que el INDEC corrigió un mes


def bajar(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return r.read()


def leer(f):
    """Hoja FOB-CIF: col 0 = año (solo en enero; '2026*' = provisorio), col 1 = mes, col 2 = exportaciones,
    col 7 = importaciones. Controla los encabezados para detectar un cambio de formato."""
    d = pd.read_excel(f, sheet_name=0, header=None)
    enc = " ".join(str(v) for v in d.iloc[:5].values.ravel() if pd.notna(v)).lower()
    if "exportaciones" not in enc or "importaciones" not in enc or "total mensual" not in enc:
        raise ValueError("los encabezados no son los esperados (¿cambió el formato?)")
    if "export" not in str(d.iat[2, 2]).lower() or "import" not in str(d.iat[2, 7]).lower():
        raise ValueError("exportaciones/importaciones no están en las columnas C y H")
    filas, anio, prov = [], None, False
    for _, r in d.iterrows():
        a = re.match(r"\s*(\d{4})(\*?)", str(r[0]))
        if a:
            anio, prov = int(a.group(1)), a.group(2) == "*"
        m = MESES.get(str(r[1]).strip().lower())
        if anio and m:
            x, i = pd.to_numeric(r[2], errors="coerce"), pd.to_numeric(r[7], errors="coerce")
            if pd.notna(x) and pd.notna(i):
                filas.append({"mes": f"{anio}-{m:02d}", "exportaciones": float(x), "importaciones": float(i), "provisorio": prov})
    if len(filas) < 300:
        raise ValueError(f"se leyeron solo {len(filas)} meses")
    return pd.DataFrame(filas).drop_duplicates("mes", keep="last").sort_values("mes").reset_index(drop=True)


def avisar(codigo, ultimo, nuevo, informe):
    if codigo == 0 and not nuevo:
        return
    clave = f"{codigo}|{ultimo}"
    marca = CARPETA / "ultimo_aviso_comercio.txt"
    if marca.exists() and marca.read_text(encoding="utf-8") == clave:
        return
    marca.write_text(clave, encoding="utf-8")
    titulo, icono, msg = {0: ("Comercio exterior: todo OK", 0x40, f"Se cargó el comercio exterior hasta {ultimo}. Sin errores."),
                          1: ("Comercio exterior: hay alertas", 0x30, "Abrí datos\\informe_comercio_indec.txt o pedile a Claude que lo revise."),
                          2: ("Comercio exterior: no se pudo actualizar", 0x10, "\n".join(informe[-5:])[:600])}[codigo]
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, msg, titulo, icono | 0x1000)
    except Exception:
        pass


def main():
    ap = argparse.ArgumentParser(description="Actualiza exportaciones e importaciones mensuales (INDEC)")
    ap.add_argument("--aviso", action="store_true", help="cartel de Windows solo si hay novedades o errores")
    args = ap.parse_args()
    L = [f"=== ACTUALIZACIÓN COMERCIO EXTERIOR (INDEC, balanza mensual) | {datetime.now():%Y-%m-%d %H:%M} ==="]
    alertas, codigo, ultimo, nuevo = [], 0, "-", False
    viejo = pd.read_parquet(SALIDA) if SALIDA.exists() else pd.DataFrame(columns=["mes", "exportaciones", "importaciones", "provisorio"])
    try:
        COPIAS.mkdir(parents=True, exist_ok=True)
        contenido = bajar(URL)
        if contenido[:4] != b"\xd0\xcf\x11\xe0":   # un .xls de verdad; si no existe, el INDEC devuelve una página HTML
            raise RuntimeError("el INDEC no devolvió una planilla .xls")
        huella = hashlib.sha256(contenido).hexdigest()[:12]
        previas = sorted(COPIAS.glob("balanmensual_*.xls"))
        if not previas or hashlib.sha256(previas[-1].read_bytes()).hexdigest()[:12] != huella:
            (COPIAS / f"balanmensual_{datetime.now():%Y-%m-%d}_{huella}.xls").write_bytes(contenido)
            L.append(f"Planilla nueva guardada en datos\\copias\\comercio (huella {huella})")
        tmp = COPIAS / "_ultima.xls"
        tmp.write_bytes(contenido)
        try:
            d = leer(tmp)
        except Exception as e:
            alertas.append(f"C04 planilla ilegible: {e}")
            raise
        malos = d[(d[["exportaciones", "importaciones"]] < 100).any(axis=1) & (d["mes"] >= "2000-01")
                  | (d[["exportaciones", "importaciones"]] > 40000).any(axis=1)]
        for _, r in malos.iterrows():
            alertas.append(f"C03 fuera de rango: {r['mes']} exportaciones {r['exportaciones']:.0f}, importaciones {r['importaciones']:.0f}")
        if len(viejo) and len(d) < len(viejo):
            alertas.append(f"C01 la planilla trae {len(d)} meses y había {len(viejo)} guardados: se conserva lo anterior")
            d = viejo
        else:
            if len(viejo):
                cmp = d.merge(viejo, on="mes", suffixes=("", "_ant"))
                for k in ("exportaciones", "importaciones"):
                    cmp[f"rev_{k}"] = (cmp[k] / cmp[f"{k}_ant"] - 1) * 100
                    for _, r in cmp[cmp[f"rev_{k}"].abs() > REVISION].iterrows():
                        alertas.append(f"C02 el INDEC corrigió {k} de {r['mes']}: {r[f'{k}_ant']:.0f} → {r[k]:.0f} ({r[f'rev_{k}']:+.1f}%)")
                nuevos = sorted(set(d["mes"]) - set(viejo["mes"]))
            else:
                nuevos = list(d["mes"])
            nuevo = bool(nuevos)
            d.to_parquet(SALIDA, index=False)
            L.append(f"Meses nuevos: {', '.join(nuevos[-6:]) if nuevos else 'ninguno'}" + (f" (y {len(nuevos) - 6} más)" if len(nuevos) > 6 else ""))
        u = d.iloc[-1]
        ultimo = u["mes"]
        a = d[d["mes"] == str(pd.Period(ultimo, "M") - 12)]
        ia = lambda k: f" ({(u[k] / a[k].iloc[0] - 1) * 100:+.1f}% interanual)" if len(a) else ""
        L.append(f"Último mes con dato: {ultimo}{' (provisorio)' if u['provisorio'] else ''} | exportaciones {u['exportaciones']:,.0f}{ia('exportaciones')}"
                 f" | importaciones {u['importaciones']:,.0f}{ia('importaciones')} (millones de USD)".replace(",", "."))
        L.append(f"Serie: {d['mes'].iloc[0]} a {ultimo}, {len(d)} meses → datos\\comercio_indec.parquet")
    except Exception as e:
        codigo = 2
        L.append(f"ERROR: no se pudo actualizar el comercio exterior del INDEC ({type(e).__name__}: {e}).")
        L.append("Queda el archivo anterior" if SALIDA.exists() else "No hay archivo anterior: replicar_comercio.py usa datos.gob.ar.")
    if alertas:
        codigo = max(codigo, 1)
    L += [""] + ([f"ALERTAS ({len(alertas)}):"] + [f"   {a}" for a in alertas] if alertas else ["ALERTAS: ninguna. Todo en orden."])
    texto = "\n".join(L)
    print(texto)
    INFORME.write_text(texto, encoding="utf-8")
    if args.aviso:
        avisar(codigo, ultimo, nuevo, L)
    sys.exit(codigo)


if __name__ == "__main__":
    main()
