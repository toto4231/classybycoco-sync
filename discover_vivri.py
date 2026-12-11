#!/usr/bin/env python3
"""Descubre productos NUEVOS en Vivri y los deja en pending.json para que tú los apruebes.
  python discover_vivri.py --descubrir   (1 vez al día: recorre la categoría)
  python discover_vivri.py --aplicar     (cada hora: aplica lo que escribiste en decisiones.txt)"""
import json, re, sys, time, pathlib, datetime, urllib.request, urllib.error
from html import unescape

BASE = "https://www.vivri.center/"
CATEGORIA = "joyeria-coco-jewel-2"      # página de categoría de Coco Jewel
PAGINA = "?pagenumber=%d"               # así pagina nopCommerce (confirmado: 26 páginas)
MAX_PAG, DELAY = 40, 3
IGNORAR = re.compile(r"bolsa|empaque", re.I)   # cosas que no son joyería
# Vivri tiene un firewall de Amazon (AWS WAF) que manda a "Human Verification" (error 405) a
# los programas que se hacen pasar por navegador. Un programa que se identifica como tal sí pasa
# (probado desde GitHub Actions el 10 dic 2026). Por eso NO nos disfrazamos de Chrome.
UA = "ClassySync/1.0 (inventario de tienda Classy by Coco Jewel)"
HEADERS = {"User-Agent": UA}
ROOT = pathlib.Path(__file__).parent
CATS = [("collar|cadena|rosario|gargantilla", "Collares"), ("broquel|arete|arracada|candongas", "Aretes"),
        ("anillo|sortija", "Anillos"), ("pulsera|esclava|brazalete", "Pulseras")]

def leer_json(nombre, defecto):
    p = ROOT / nombre
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else defecto
def guardar(nombre, data):
    (ROOT / nombre).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

def get(url):
    """-> (estado HTTP, url final, texto). Estado 0 = no hubo conexión."""
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=30) as r:
            st, fin, txt = r.status, r.geturl(), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        st, fin, txt = e.code, "", ""
        try:
            if "Human Verification" in e.read().decode("utf-8", "replace"):
                print("  OJO: el firewall de Vivri pidió verificación humana al pedir %s" % url)
        except Exception:
            pass
    except Exception as e:
        print("  No se pudo conectar con Vivri (%s: %s) al pedir %s" % (type(e).__name__, e, url))
        return 0, "", ""
    if st not in (200, 404): print("  Vivri respondió con error HTTP %s al pedir %s" % (st, url))
    return st, fin, txt

def fetch(url):
    st, _, txt = get(url)
    return txt if st == 200 else None

def productos(html):
    """Saca slug, nombre, precio e imagen de cada tarjeta de producto del listado."""
    out = {}
    for blk in re.split(r'(?=<div[^>]+class="[^"]*product-item)', html)[1:]:
        h = re.search(r'class="product-title"[^>]*>\s*<a[^>]+href="([^"#?]+)"[^>]*>(.*?)</a>', blk, re.S) \
            or re.search(r'<a[^>]+href="([^"#?]+)"[^>]*title="([^"]+)"', blk)
        if not h: continue
        slug = h.group(1).replace(BASE, "").strip("/")
        if not slug or "/" in slug: continue
        nombre = unescape(re.sub(r"<[^>]+>", "", h.group(2))).strip()
        pr = re.search(r"\$\s?([\d,]+\.\d{2})", blk)
        im = re.search(r'<img[^>]+(?:data-lazyloadsrc|src)="([^"]+)"', blk)
        out[slug] = {"n": nombre, "price": float(pr.group(1).replace(",", "")) if pr else None,
                     "img": im.group(1) if im else None}
    return out

def categoria(nombre):
    for rx, c in CATS:
        if re.search(rx, nombre, re.I): return c
    return "Otros"

def descubrir():
    vigilados = set(leer_json("products.json", []))
    rechazados = set(leer_json("rechazados.json", []))
    previo = {i["slug"]: i for i in leer_json("pending.json", {"items": []})["items"]}
    vistos, hoy = {}, datetime.date.today().isoformat()
    for n in range(1, MAX_PAG + 1):
        if n > 1: time.sleep(DELAY)
        html = fetch(BASE + CATEGORIA + (PAGINA % n if n > 1 else ""))
        if html is None: print("ERROR de red en página", n); sys.exit(1)
        pag = productos(html)
        if n == 1 and not pag:
            print("ERROR: no se encontró ningún producto en la página 1. Vivri cambió su diseño."); sys.exit(1)
        if not [s for s in pag if s not in vistos]: break     # página repetida/vacía: se acabó
        vistos.update(pag)
    nuevos = [dict(slug=s, url=BASE + s, cat=categoria(d["n"]), first_seen=previo.get(s, {}).get("first_seen", hoy), **d)
              for s, d in vistos.items()
              if s not in vigilados and s not in rechazados and not IGNORAR.search(d["n"])]
    guardar("pending.json", {"updated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "items": nuevos})
    print("Recorridos %d productos · %d pendientes por revisar" % (len(vistos), len(nuevos)))

def aplicar():
    f = ROOT / "decisiones.txt"
    if not f.exists(): return
    lineas = [l.strip() for l in f.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    if not lineas: return
    prods, rech = leer_json("products.json", []), leer_json("rechazados.json", [])
    pend = leer_json("pending.json", {"items": []}); info = {i["slug"]: i for i in pend["items"]}
    cat = leer_json("catalog.json", {"updated": "", "items": {}}); a = r = 0
    for l in lineas:
        slug = l[1:].strip()
        if l[0] == "+" and slug and slug not in prods:
            prods.append(slug); a += 1; i = info.get(slug, {})
            cat["items"].setdefault(slug, {"n": i.get("n"), "price": i.get("price"), "img": i.get("img"), "cat": i.get("cat"),
                                           "url": BASE + slug, "status": "desconocido", "strikes": 0, "nuevo": True})
        elif l[0] == "-" and slug and slug not in rech:
            rech.append(slug); r += 1
    pend["items"] = [i for i in pend["items"] if i["slug"] not in prods and i["slug"] not in rech]
    guardar("products.json", prods); guardar("rechazados.json", rech); guardar("pending.json", pend); guardar("catalog.json", cat)
    f.write_text("# Pega aquí las líneas del panel de pendientes: +slug (aprobar) / -slug (rechazar)\n", encoding="utf-8")
    print("Aprobados: %d · Rechazados: %d" % (a, r))

if __name__ == "__main__":
    {"--descubrir": descubrir, "--aplicar": aplicar}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: print(__doc__))()
