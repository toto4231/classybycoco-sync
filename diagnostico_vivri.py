"""
Diagnóstico de acceso a vivri.center - versión 3
-------------------------------------------------
Lo que encontró la primera corrida en GitHub:
- Vivri está detrás de un firewall de Amazon (AWS WAF). El 405 es su página de "Human Verification".
- Las peticiones que se presentan como NAVEGADOR reciben el 405.
- Las peticiones que se presentan como programa (Python) SÍ pasan.

Esta versión confirma eso en las páginas que de verdad leen los scripts:
1) la categoría de Coco Jewel y su paginación
2) una ficha de producto real (toma la primera que aparezca en la categoría)
3) muchas peticiones seguidas, para ver si después de un rato también bloquea

Uso:  python diagnostico_vivri.py
"""

import json, re, subprocess, sys, time, urllib.request, urllib.error
from collections import Counter

BASE = "https://www.vivri.center/"
CATEGORIA = "joyeria-coco-jewel-2"
DELAY = 3

UA_CHROME = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
             "Chrome/131.0.0.0 Safari/537.36")
VARIANTES = {
    "robot (Python)":      {"User-Agent": "Python-urllib/3"},
    "robot identificado":  {"User-Agent": "ClassySync/1.0 (inventario de tienda Classy by Coco Jewel)"},
    "robot + Accept html": {"User-Agent": "Python-urllib/3", "Accept": "text/html,application/xhtml+xml"},
    "navegador":           {"User-Agent": UA_CHROME, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                            "Accept-Language": "es-MX,es;q=0.9", "Upgrade-Insecure-Requests": "1"},
}


def ip_publica():
    try:
        with urllib.request.urlopen("https://api.ipify.org?format=json", timeout=10) as r:
            return json.loads(r.read().decode())["ip"]
    except Exception as e:
        return "(no se pudo obtener: %s)" % e


def pedir(url, headers):
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.headers.get("server", ""), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try:
            cuerpo = e.read().decode("utf-8", "replace")
        except Exception:
            cuerpo = ""
        return e.code, e.headers.get("server", ""), cuerpo
    except Exception as e:
        return None, "", "%s: %s" % (type(e).__name__, e)


def resumen(status, server, cuerpo):
    s = "código %s · server %s" % (status, server or "?")
    if "Human Verification" in cuerpo:
        s += " · PÁGINA DE VERIFICACIÓN (bloqueado)"
    if status == 200:
        s += " · %d caracteres · tarjetas product-item: %d · bloque stock-qty-text: %s" % (
            len(cuerpo), cuerpo.count("product-item"), "sí" if "stock-qty-text" in cuerpo else "no")
    return s


def primer_producto(html):
    for blk in re.split(r'(?=<div[^>]+class="[^"]*product-item)', html)[1:]:
        h = re.search(r'class="product-title"[^>]*>\s*<a[^>]+href="([^"#?]+)"', blk)
        if h:
            slug = h.group(1).replace(BASE, "").strip("/")
            if slug and "/" not in slug:
                return slug
    return None


def main():
    print("=" * 70)
    print("IP pública:", ip_publica())
    print("=" * 70)

    # 1) Categoría con cada variante
    cat_url = BASE + CATEGORIA
    html_cat = ""
    print("\n### Categoría: %s" % cat_url)
    for nombre, h in VARIANTES.items():
        st, srv, cuerpo = pedir(cat_url, h)
        print("  %-22s %s" % (nombre, resumen(st, srv, cuerpo)))
        if st == 200 and not html_cat:
            html_cat = cuerpo
        time.sleep(DELAY)

    # 2) Ficha de producto real
    slug = primer_producto(html_cat) if html_cat else None
    print("\n### Ficha de producto: %s" % (slug or "(no se pudo sacar ninguna de la categoría)"))
    if slug:
        for nombre, h in VARIANTES.items():
            st, srv, cuerpo = pedir(BASE + slug, h)
            print("  %-22s %s" % (nombre, resumen(st, srv, cuerpo)))
            time.sleep(DELAY)

    # 3) Prueba de resistencia: 26 páginas de la categoría seguidas, como robot identificado
    print("\n### Prueba de resistencia: 26 páginas de la categoría, una cada %d s (robot identificado)" % DELAY)
    codigos, productos = Counter(), 0
    for n in range(1, 27):
        url = cat_url + ("?pagenumber=%d" % n if n > 1 else "")
        st, srv, cuerpo = pedir(url, VARIANTES["robot identificado"])
        bloqueado = "Human Verification" in cuerpo
        codigos["%s%s" % (st, " (verificación)" if bloqueado else "")] += 1
        if st == 200:
            productos += cuerpo.count("product-item")
        if st != 200:
            print("  página %d: %s" % (n, resumen(st, srv, cuerpo)))
        time.sleep(DELAY)
    print("  Resultado: %s · tarjetas encontradas en total: %d" % (dict(codigos), productos))

    print("\nListo. Copia todo este texto y pégamelo en el chat.")


if __name__ == "__main__":
    main()
