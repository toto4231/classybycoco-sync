#!/usr/bin/env python3
"""Lee las fichas de Vivri (Coco Jewel) y escribe catalog.json.
Solo librería estándar. Uso: python sync_vivri.py"""
import json, re, sys, time, datetime, pathlib, urllib.request, urllib.error
from html import unescape
import discover_vivri as dv
import stock_vivri

# Stock exacto: se pregunta al carrito de Vivri (como visitante) cuántas piezas hay, y ese número
# se pone en Shopify. True = en todas las piezas; False = solo en las de "poca disponibilidad".
CONSULTAR_TODAS = True

BASE = "https://www.vivri.center/"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
           "Accept-Language": "es-MX,es;q=0.9", "Upgrade-Insecure-Requests": "1"}
DELAY = 3          # segundos entre peticiones (no saturar a Vivri)
CONFIRMAR = 2      # corridas seguidas antes de marcar agotado/eliminado
MAX_FALLAS = 0.30  # si más de 30% sale "desconocido", la corrida falla y GitHub te avisa
ROOT = pathlib.Path(__file__).parent

AGOTADO = re.compile(r"agotad|sin disponibilidad|no disponible|sin existencias")

def fetch(slug):
    return dv.get(BASE + slug)       # (estado, url final, texto); estado 0 = error de red, NO es "eliminado"

def texto(html):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    return unescape(re.sub(r"<[^>]+>", " ", t)).lower()

def meta(html, prop):
    m = re.search(r'<meta[^>]+(?:property|name)="%s"[^>]+content="([^"]*)"' % re.escape(prop), html, re.I)
    return unescape(m.group(1)) if m else None

def precio(html):
    m = (re.search(r'"price":\s*"([\d.,]+)"', html)
         or re.search(r'itemprop="price"[^>]*content="([\d.,]+)"', html, re.I)
         or re.search(r'content="([\d.,]+)"[^>]*itemprop="price"', html, re.I)
         or re.search(r"\$\s?([\d,]+\.\d{2})", texto(html)))
    return float(m.group(1).replace(",", "")) if m else None

def tallas(html):
    """Lee las opciones (tallas) de la ficha de Vivri.
    Devuelve {"Talla": {"#7": False, "#9": True}} donde True = hay, False = agotada."""
    res = {}
    for dl in re.finditer(r'<dl[^>]*data-vv-name="([^"]+)"[^>]*>(.*?)</dl>', html, re.S | re.I):
        nombre, cuerpo = unescape(dl.group(1)), dl.group(2)
        ops = {}
        for li in re.finditer(r'<li\b([^>]*)>(.*?)</li>', cuerpo, re.S | re.I):
            attrs, inner = li.group(1), li.group(2)
            t = re.search(r'title="([^"]+)"', attrs)
            if not t:
                continue
            apagada = ("vv-off" in attrs) or ("vv-agotado" in inner) or ("disabled" in inner)
            ops[unescape(t.group(1)).strip()] = not apagada
        if ops:
            res[nombre] = ops
    return res

def disponibilidad(html):
    """Texto del bloque 'Disponibilidad' de la ficha (p. ej. 'Producto Disponible')."""
    m = re.search(r'class="stock-qty-text"[^>]*>(.*?)</div>', html, re.S | re.I)
    return unescape(re.sub(r"<[^>]+>", " ", m.group(1))).strip().lower() if m else None

def estado(html):
    """-> (estado, tallas). Solo lee el bloque de disponibilidad y la lista de tallas,
    NUNCA el texto de toda la página (ahí hay avisos ocultos y productos relacionados)."""
    txt, tl = disponibilidad(html), tallas(html)
    if txt is None:
        return "desconocido", tl          # no encontramos el bloque: no tocar nada
    sin_stock = bool(AGOTADO.search(txt))
    con_stock = bool(re.search(r"disponib", txt)) and not sin_stock   # "Producto Disponible" y "Producto con poca disponibilidad"
    opciones = tl.get("Talla") or (next(iter(tl.values())) if tl else {})
    if opciones:
        if all(not v for v in opciones.values()):
            return "agotado", tl          # todas las tallas agotadas
        if sin_stock:
            return "desconocido", tl      # la ficha se contradice: mejor no tocar
        return "disponible", tl           # queda al menos una talla
    if sin_stock: return "agotado", tl
    if con_stock: return "disponible", tl
    return "desconocido", tl

def plano(tl):
    """{"Talla": {"#7": False}} -> {"#7": False} (usa el grupo 'Talla' o el primero)."""
    if not tl: return {}
    return tl.get("Talla") or next(iter(tl.values()))

def confirmar_tallas(item, nuevas):
    """Una talla solo pasa a agotada tras CONFIRMAR corridas seguidas; volver a 'hay' es inmediato."""
    viejas, pend, res = item.get("tallas", {}), dict(item.get("tallas_pend", {})), {}
    for t, hay in nuevas.items():
        if t not in viejas or hay == viejas[t] or hay:
            res[t] = hay; pend.pop(t, None)
        else:
            pend[t] = pend.get(t, 0) + 1
            if pend[t] >= CONFIRMAR: res[t] = False; pend.pop(t, None)
            else: res[t] = viejas[t]
    for t in viejas:                      # una talla que dejó de salir: no se toca
        res.setdefault(t, viejas[t])
    item["tallas"], item["tallas_pend"] = res, pend

def leer(slug):
    op = None
    if CONSULTAR_TODAS: op, code, final, html = stock_vivri.abrir(slug)   # misma visita sirve para el carrito
    else: code, final, html = fetch(slug)
    if code == 0: return {"status": "desconocido", "motivo": "error de red"}
    if code == 404 or final.rstrip("/") == BASE.rstrip("/"):
        return {"status": "eliminado"}
    if code != 200: return {"status": "desconocido", "motivo": "HTTP %s" % code}
    st, tl = estado(html)
    res = {"status": st, "tallas": tl, "price": precio(html),
           "n": (meta(html, "og:title") or "").replace("VIVRI |", "").strip() or None,
           "img": meta(html, "og:image")}
    # Las piezas con tallas no se consultan: el carrito solo diría el stock de una talla.
    if st == "disponible" and not tl and (CONSULTAR_TODAS or "poca" in (disponibilidad(html) or "")):
        if op is None: time.sleep(DELAY)
        n, por_que = stock_vivri.consultar(slug, op=op, html=html)
        if n is None: print("  (no se pudo saber el stock exacto de %s: %s)" % (slug, por_que))
        else:
            res["stock"] = n
            if n == 0: res["status"] = "agotado"      # pasa por la misma confirmación de 2 lecturas
    return res

def main():
    slugs = json.loads((ROOT / "products.json").read_text(encoding="utf-8"))
    prev_file = ROOT / "catalog.json"
    prev = json.loads(prev_file.read_text(encoding="utf-8"))["items"] if prev_file.exists() else {}
    out, malos = {}, 0
    for i, slug in enumerate(slugs):
        if i: time.sleep(DELAY)
        old = prev.get(slug, {})
        new = leer(slug)
        st = new["status"]
        item = dict(old); item["url"] = BASE + slug
        for k in ("n", "img", "price"):
            if new.get(k): item[k] = new[k]
        if st == "desconocido":
            malos += 1; item["strikes"] = 0          # no tocamos el estado anterior
            item.setdefault("status", "desconocido")
        elif st in ("agotado", "eliminado"):
            s = (old.get("strikes", 0) + 1) if old.get("status") != st else CONFIRMAR
            item["strikes"] = s
            item["status"] = st if s >= CONFIRMAR else old.get("status", "desconocido")
        else:
            item["status"] = st; item["strikes"] = 0
        if st != "desconocido": item["stock"] = new.get("stock")   # None = no se consultó (hay de sobra)
        if st != "desconocido" and new.get("tallas"):
            confirmar_tallas(item, plano(new["tallas"]))
        out[slug] = item
        tl = item.get("tallas") or {}
        det = ("  tallas: " + " ".join("%s=%s" % (k, "si" if v else "AGOTADA") for k, v in tl.items())) if tl else ""
        if item.get("stock") is not None: det += "  stock exacto: %d" % item["stock"]
        print("%-60s %s%s%s" % (slug[:60], item["status"], " (verificando)" if item["strikes"] and item["status"] != st else "", det))
    data = {"updated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "items": out}
    prev_file.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    if slugs and malos / len(slugs) > MAX_FALLAS:
        print("ERROR: %d de %d fichas no se pudieron leer. Vivri cambió su página o bloqueó." % (malos, len(slugs)))
        sys.exit(1)

if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--probar":   # python sync_vivri.py --probar ficha.html
        h = pathlib.Path(sys.argv[2]).read_text(encoding="utf-8", errors="replace")
        print(estado(h), "| precio:", precio(h))
    else:
        main()
