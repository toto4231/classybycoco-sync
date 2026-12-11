#!/usr/bin/env python3
"""Pregunta a Vivri cuántas piezas exactas hay de un producto, como lo haría un cliente sin sesión:
abre la ficha, intenta agregar 99 piezas al carrito y lee el máximo que Vivri dice que se puede agregar.
Cada consulta usa un carrito de visitante nuevo que se tira al terminar (no toca tu cuenta).

  python stock_vivri.py --probar <slug> [<slug> ...]   muestra todo lo que responde Vivri (para revisar)
"""
import json, re, sys, time, http.cookiejar, urllib.parse, urllib.request, urllib.error
from html import unescape
import discover_vivri as dv

PEDIR = 99   # cantidad que se intenta agregar; si Vivri la acepta, hay 99 o más


def _abridor():
    """Navegación de visitante nueva, con sus propias cookies (carrito desechable)."""
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def _pedir(op, url, datos=None, extra=None):
    h = dict(dv.HEADERS, **(extra or {}))
    body = urllib.parse.urlencode(datos).encode() if datos is not None else None
    try:
        with op.open(urllib.request.Request(url, data=body, headers=h), timeout=30) as r:
            return r.status, r.geturl(), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try: txt = e.read().decode("utf-8", "replace")
        except Exception: txt = ""
        return e.code, "", txt
    except Exception as e:
        return 0, "", "%s: %s" % (type(e).__name__, e)


def abrir(slug):
    """Abre la ficha como visitante nuevo. -> (navegación, estado HTTP, url final, html).
    La misma navegación sirve después para consultar el carrito sin volver a pedir la ficha."""
    op = _abridor()
    st, fin, html = _pedir(op, dv.BASE + slug)
    if st not in (200, 404): print("  Vivri respondió con error HTTP %s al pedir %s" % (st, slug))
    return op, st, fin, html


def _formulario(html):
    """Campos del formulario de la ficha (lo mismo que manda el botón 'Agregar al carrito')."""
    m = re.search(r'<form[^>]+id="product-details-form".*?</form>', html, re.S | re.I)
    zona = m.group(0) if m else html
    campos = {}
    for inp in re.finditer(r'<input\b([^>]*)>', zona, re.I):
        a = inp.group(1)
        n = re.search(r'name="([^"]+)"', a)
        if not n: continue
        tipo = (re.search(r'type="([^"]+)"', a) or [None, "text"])[1].lower()
        v = unescape((re.search(r'value="([^"]*)"', a) or [None, ""])[1])
        if tipo in ("radio", "checkbox"):
            if "checked" in a or n.group(1) not in campos: campos[n.group(1)] = v
        elif tipo not in ("submit", "button", "image"):
            campos[n.group(1)] = v
    for sel in re.finditer(r'<select[^>]+name="([^"]+)"[^>]*>(.*?)</select>', zona, re.S | re.I):
        ops = re.findall(r'<option\b([^>]*)value="([^"]*)"', sel.group(2), re.I)
        if ops:
            elegida = next((v for a, v in ops if "selected" in a), ops[0][1])
            campos[sel.group(1)] = unescape(elegida)
    return campos


def consultar(slug, detalle=False, op=None, html=None):
    """-> (piezas, explicación). piezas = None si no se pudo saber.
    Si ya se abrió la ficha con abrir(), se pasan op y html para no pedirla dos veces."""
    if op is None or html is None:
        op, st, _, html = abrir(slug)
        if detalle: print("  ficha: HTTP %s, %d caracteres" % (st, len(html)))
        if st != 200: return None, "la ficha respondió HTTP %s" % st
    url = re.search(r'(/addproducttocart/details/\d+/\d+)', html)
    if not url: return None, "no encontré el botón de agregar al carrito en la ficha"
    campos = _formulario(html)
    cant = [k for k in campos if k.endswith("EnteredQuantity")]
    if not cant: return None, "no encontré la casilla de cantidad"
    campos[cant[0]] = str(PEDIR)
    if detalle:
        print("  botón: %s" % url.group(1))
        print("  campos que se envían: %s" % ", ".join("%s=%s" % (k, ("…" if "Token" in k else v)) for k, v in campos.items()))
    time.sleep(1)
    st, _, txt = _pedir(op, dv.BASE.rstrip("/") + url.group(1), campos,
                     {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json, text/javascript, */*",
                      "Referer": dv.BASE + slug})
    if detalle: print("  respuesta del carrito: HTTP %s · %s" % (st, txt[:600].replace("\n", " ")))
    if st != 200: return None, "el carrito respondió HTTP %s" % st
    try: r = json.loads(txt)
    except ValueError: return None, "el carrito no respondió con datos"
    if r.get("success"): return PEDIR, "aceptó %d piezas (hay %d o más)" % (PEDIR, PEDIR)
    msg = r.get("message")
    msg = " ".join(msg) if isinstance(msg, list) else str(msg or "")
    msg = unescape(re.sub(r"<[^>]+>", " ", msg)).strip()
    if re.search(r"fuera de stock|no disponible|agotad", msg, re.I): return 0, msg
    nums = re.findall(r"\d+", msg)
    if re.search(r"m[aá]xim|disponib|existenc|stock|inventario", msg, re.I) and nums:
        return int(nums[-1]), msg
    return None, "mensaje que no entendí: %s" % msg[:200]


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "--probar" and len(a) > 1:
        for i, slug in enumerate(a[1:]):
            if i: time.sleep(dv.DELAY)
            print("\n### %s" % slug)
            piezas, por_que = consultar(slug, detalle=True)
            print("  RESULTADO: %s piezas · %s" % (piezas if piezas is not None else "?", por_que))
    else:
        print(__doc__)
