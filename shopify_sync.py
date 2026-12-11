#!/usr/bin/env python3
"""Conecta el catálogo de Vivri con tu tienda de Shopify.
  python shopify_sync.py --emparejar                 liga cada producto de Shopify con su ficha de Vivri
  python shopify_sync.py --sincronizar               SIMULACIÓN: solo dice qué cambiaría (no toca nada)
  python shopify_sync.py --sincronizar --aplicar     cambia la tienda de verdad
  agrega  --solo <slug>  para probar con una sola pieza.
Parejas a mano: parejas_manual.json  {"Título exacto en Shopify": "slug-de-vivri"  o  "ignorar"
                                      o  {"45 cm": "slug-de-vivri", "60 cm": "otro-slug"} (una ficha por variante)}
Variables de entorno: SHOPIFY_SHOP (ej. classybycoco), SHOPIFY_CLIENT_ID, SHOPIFY_CLIENT_SECRET"""
import json, os, re, sys, time, uuid, difflib, unicodedata, pathlib, urllib.request, urllib.error
import discover_vivri as dv
import sync_vivri as sv

API = "2026-10"
STOCK_QTY = 5                # piezas que se ponen cuando no se sabe el número exacto (p. ej. tallas de anillos)
ACTUALIZAR_PRECIOS = False   # False = solo avisa si Vivri cambió un precio
PARECIDO = 0.88              # qué tan parecidos deben ser dos nombres para emparejarlos solos (0 a 1)
ROOT = pathlib.Path(__file__).parent
SHOP = os.environ.get("SHOPIFY_SHOP", "").replace(".myshopify.com", "")
_tok = {}

def leer(nombre, defecto):
    p = ROOT / nombre
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else defecto
def guardar(nombre, data):
    (ROOT / nombre).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

def http(url, body, headers):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise SystemExit("ERROR de Shopify (%s): %s" % (e.code, e.read().decode()[:300]))

def token():
    if "t" not in _tok:
        if not (SHOP and os.environ.get("SHOPIFY_CLIENT_ID") and os.environ.get("SHOPIFY_CLIENT_SECRET")):
            raise SystemExit("ERROR: faltan SHOPIFY_SHOP / SHOPIFY_CLIENT_ID / SHOPIFY_CLIENT_SECRET.")
        r = http("https://%s.myshopify.com/admin/oauth/access_token" % SHOP,
                 {"client_id": os.environ["SHOPIFY_CLIENT_ID"], "client_secret": os.environ["SHOPIFY_CLIENT_SECRET"],
                  "grant_type": "client_credentials"}, {})
        if "access_token" not in r: raise SystemExit("ERROR: Shopify no entregó acceso: %s" % r)
        _tok["t"] = r["access_token"]
    return _tok["t"]

def gql(query, variables=None):
    for intento in range(4):
        r = http("https://%s.myshopify.com/admin/api/%s/graphql.json" % (SHOP, API),
                 {"query": query, "variables": variables or {}}, {"X-Shopify-Access-Token": token()})
        if "errors" in r and "THROTTLED" in json.dumps(r["errors"]):
            time.sleep(2 + intento * 2); continue
        if "errors" in r: raise SystemExit("ERROR GraphQL: %s" % json.dumps(r["errors"])[:400])
        return r["data"]
    raise SystemExit("ERROR: Shopify pide ir más despacio; reintenta más tarde.")

def revisar(data, clave):
    errs = (data.get(clave) or {}).get("userErrors") or []
    if errs: raise SystemExit("ERROR en %s: %s" % (clave, json.dumps(errs)[:300]))

PRODUCTOS = """query($after:String){ products(first:20, after:$after){ pageInfo{hasNextPage endCursor}
 nodes{ id title handle status variants(first:50){ nodes{ id title price inventoryPolicy selectedOptions{name value}
  inventoryItem{ id tracked inventoryLevels(first:5){ nodes{ location{id} quantities(names:["available"]){quantity} } } } } } } } }"""

def productos_shopify():
    out, after = {}, None
    while True:
        d = gql(PRODUCTOS, {"after": after})["products"]
        for p in d["nodes"]: out[p["id"]] = p
        if not d["pageInfo"]["hasNextPage"]: return out
        after = d["pageInfo"]["endCursor"]

ERRATAS = {"borquel": "broquel", "trejido": "tejido",   # faltas de ortografía conocidas en Vivri
           "charm": "dije"}                             # en la tienda se llaman Charm; en Vivri, Dije

def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return " ".join(ERRATAS.get(w, w) for w in s.split())

def norm_nombre(s):
    """Como norm, pero quita el código de talla que Vivri pone en pulseras y cadenas ("Talla 1607", "4505")."""
    s = norm(s)
    s = re.sub(r"\btalla \d{3,4}\b", " ", s)
    s = re.sub(r"\b\d{4}\b\s*$", " ", s)
    return re.sub(r"\s+", " ", s).strip()

def slugs_de(m):
    """Todas las fichas de Vivri que vigila un producto (una, o una por variante)."""
    return list(m["variantes"].values()) if m.get("variantes") else [m["slug"]]

# ---------- 1) emparejar ----------
def leer_vivri_completo():
    vivri, n = {}, 1
    while n <= dv.MAX_PAG:
        if n > 1: time.sleep(dv.DELAY)
        html = dv.fetch(dv.BASE + dv.CATEGORIA + (dv.PAGINA % n if n > 1 else ""))
        if html is None: raise SystemExit("ERROR de red leyendo Vivri, página %d" % n)
        pag = dv.productos(html)
        if not [s for s in pag if s not in vivri]: break
        vivri.update(pag); n += 1
    if not vivri: raise SystemExit("ERROR: no se encontró ningún producto en Vivri.")
    return vivri

TONOS = {"blanco", "dorado", "amarillo", "rosa", "rosado"}

def por_parecido(clave, idx):
    """Busca el nombre más parecido. Solo lo acepta si es claro (muy parecido y sin empate),
    y nunca entre piezas de distinto tono de oro (p. ej. Oro Blanco con Oro Dorado)."""
    tono = TONOS & set(clave.split())
    cand = [k for k in idx if not (tono and (TONOS & set(k.split())) and (TONOS & set(k.split())) != tono)]
    puntos = sorted(((difflib.SequenceMatcher(None, clave, k).ratio(), k) for k in cand), reverse=True)[:2]
    if not puntos or puntos[0][0] < PARECIDO: return None, []
    mejor, k = puntos[0]
    if len(idx[k]) > 1: return None, idx[k]
    if len(puntos) > 1 and mejor - puntos[1][0] < 0.03: return None, idx[k] + idx[puntos[1][1]]
    return idx[k][0], []

def por_direccion(p):
    """Prueba la ficha de Vivri con la misma dirección (handle) que el producto en Shopify.
    Sirve para piezas que ya no salen en el listado de la categoría (p. ej. agotadas)."""
    if not p.get("handle"): return None
    time.sleep(dv.DELAY)
    st, fin, html = dv.get(dv.BASE + p["handle"])
    if st != 200 or fin.rstrip("/") == dv.BASE.rstrip("/"): return None
    nombre = (sv.meta(html, "og:title") or "").replace("VIVRI |", "").strip()
    if nombre and difflib.SequenceMatcher(None, norm_nombre(nombre), norm_nombre(p["title"])).ratio() >= PARECIDO:
        return p["handle"]
    return None

def emparejar():
    shop = productos_shopify()
    vivri = leer_vivri_completo()
    manual = leer("parejas_manual.json", {})
    anterior = leer("mapa.json", {})   # parejas de la corrida pasada
    idx = {}
    for slug, d in vivri.items():
        if not dv.IGNORAR.search(d["n"]): idx.setdefault(norm_nombre(d["n"]), []).append(slug)

    mapa, sin, revisar_lista, ignorados = {}, [], [], []
    for pid, p in shop.items():
        t = p["title"]
        if t in manual:
            v = manual[t]
            if v == "ignorar": ignorados.append(t)
            elif isinstance(v, dict): mapa[pid] = {"slug": next(iter(v.values())), "variantes": v, "titulo": t, "metodo": "a mano, por variante"}
            else: mapa[pid] = {"slug": v, "titulo": t, "metodo": "a mano"}
            continue
        clave = norm_nombre(t)
        c = idx.get(clave, [])
        if len(c) == 1:
            mapa[pid] = {"slug": c[0], "titulo": t, "metodo": "nombre"}; continue
        if len(c) > 1:
            sin.append({"id": pid, "titulo": t, "motivo": "varias coincidencias", "opciones": c}); continue
        prev = anterior.get(pid)
        if prev and not prev.get("variantes") and prev.get("metodo") != "a mano":
            # Ya estaba ligada y ahora no sale en el listado: casi siempre es porque se agotó.
            # Se conserva la pareja para que la sincronización la ponga en 0 (o en borrador si Vivri la borró).
            mapa[pid] = dict(prev, titulo=t, metodo="anterior (no sale en el listado; quizá agotada)")
            revisar_lista.append((t, "(se conserva la pareja anterior; no sale en el listado, quizá agotada)", prev["slug"])); continue
        slug, opciones = por_parecido(clave, idx)
        if slug:
            mapa[pid] = {"slug": slug, "titulo": t, "metodo": "parecido", "nombre_vivri": vivri[slug]["n"]}
            revisar_lista.append((t, vivri[slug]["n"], slug)); continue
        if opciones:
            sin.append({"id": pid, "titulo": t, "motivo": "varias parecidas", "opciones": opciones}); continue
        slug = por_direccion(p)
        if slug:
            mapa[pid] = {"slug": slug, "titulo": t, "metodo": "dirección (no sale en el listado)"}
            revisar_lista.append((t, "(misma dirección; no sale en el listado, quizá agotada)", slug)); continue
        sin.append({"id": pid, "titulo": t, "motivo": "no se encontró en Vivri", "opciones": []})

    # Dos productos de Shopify no pueden seguir la misma ficha de Vivri (pasa cuando la buena está agotada
    # y no sale en el listado, y el script toma la más parecida). Las parejas automáticas repetidas se sueltan.
    usos = {}
    for pid, m in mapa.items():
        for sl in slugs_de(m): usos.setdefault(sl, []).append(pid)
    for sl, pids in usos.items():
        if len(pids) < 2: continue
        for pid in [x for x in pids if not mapa[x]["metodo"].startswith("a mano")]:
            sin.append({"id": pid, "titulo": mapa[pid]["titulo"], "motivo": "comparte ficha de Vivri con otro producto", "opciones": [sl]})
            del mapa[pid]
    guardar("mapa.json", mapa); guardar("sin_pareja.json", sin)
    guardar("products.json", sorted({s for m in mapa.values() for s in slugs_de(m)}))
    print("Vivri: %d productos · Shopify: %d productos · emparejados: %d · sin pareja: %d · ignorados a mano: %d"
          % (len(vivri), len(shop), len(mapa), len(sin), len(ignorados)))
    if revisar_lista:
        print("\nEMPAREJADOS SIN NOMBRE IDÉNTICO (revisa que sean la misma pieza):")
        for t, nv, s in revisar_lista: print("  %s  ->  %s  [%s]" % (t, nv, s))
    if sin:
        print("\nSIN PAREJA:")
        for s in sin: print("  %s - %s %s" % (s["titulo"], s["motivo"], s["opciones"] or ""))

# ---------- 2) sincronizar ----------
def tallaLabel(v):
    for o in v["selectedOptions"]:
        if norm(o["name"]) in ("talla", "size"): return norm(o["value"]).replace(" ", "")
    return norm(v["selectedOptions"][0]["value"]).replace(" ", "") if v["selectedOptions"] else ""

def cantidad(v):
    niv = v["inventoryItem"]["inventoryLevels"]["nodes"]
    if not niv: return None, None
    return niv[0]["quantities"][0]["quantity"], niv[0]["location"]["id"]

def planear(prod, item):
    """Devuelve la lista de acciones para un producto de Shopify, según lo que dice Vivri."""
    acc, st = [], item.get("status")
    if st == "desconocido" or st is None: return [("aviso", "sin datos confiables de Vivri todavía; no se toca")]
    if st == "eliminado":
        return [("borrador", "Vivri ya no tiene esta pieza: la pasaría a borrador")] if prod["status"] == "ACTIVE" else []
    tallas = {norm(k).replace(" ", ""): v for k, v in (item.get("tallas") or {}).items()}
    pr = item.get("price")
    stock = item.get("stock")          # stock exacto de Vivri (carrito), si se pudo consultar
    exacto = isinstance(stock, int) and stock > 0
    objetivo = stock if exacto else STOCK_QTY
    detalle = "Vivri tiene %d → inventario %d" % (stock, objetivo) if exacto else "Vivri: hay → inventario %d" % objetivo
    for v in prod["variants"]["nodes"]:
        lab = tallaLabel(v)
        if st == "agotado": hay = False
        elif tallas and lab in tallas: hay = tallas[lab]
        elif tallas and len(prod["variants"]["nodes"]) > 1:
            acc.append(("aviso", "talla %s no aparece en Vivri; no se toca" % (lab or v["title"]))); continue
        elif tallas: hay = (st == "disponible")   # en Shopify es una sola pieza aunque Vivri tenga opciones (largo, grosor)
        else: hay = (st == "disponible")
        nombre = "talla %s" % v["title"] if v["title"] != "Default Title" else "pieza"
        if not v["inventoryItem"]["tracked"]: acc.append(("rastrear", nombre, v["inventoryItem"]["id"], "activar conteo de inventario"))
        q, loc = cantidad(v)
        # Con número exacto, Shopify queda igual que Vivri; sin él, se pone STOCK_QTY solo si está en 0 o por encima.
        if hay and (q != objetivo if exacto else not (q and 0 < q <= objetivo)): acc.append(("cantidad", nombre, v["inventoryItem"]["id"], loc, objetivo, q, detalle))
        if not hay and q != 0: acc.append(("cantidad", nombre, v["inventoryItem"]["id"], loc, 0, q, "Vivri: AGOTADA → inventario 0"))
        if v["inventoryPolicy"] != "DENY": acc.append(("politica", nombre, v["id"], "no permitir vender sin inventario"))
        if pr and abs(float(v["price"]) - pr) > 0.01: acc.append(("precio", nombre, v["id"], pr, "Vivri cambió el precio: $%s → $%s" % (v["price"], pr)))
    return acc

def planear_por_variante(prod, variantes, cat):
    """Para un producto de Shopify cuyas variantes son piezas distintas en Vivri (p. ej. 45 cm y 60 cm)."""
    clave = {norm(k).replace(" ", ""): s for k, s in variantes.items()}
    acc = []
    for v in prod["variants"]["nodes"]:
        slug = clave.get(tallaLabel(v))
        if not slug: acc.append(("aviso", "variante %s sin ficha de Vivri asignada; no se toca" % v["title"])); continue
        item = dict(cat.get(slug) or {})
        if not item: acc.append(("aviso", "sin datos de Vivri para %s (corre sync_vivri.py)" % slug)); continue
        if item.get("status") == "eliminado": item["status"] = "agotado"   # solo esa variante va a 0; el producto no pasa a borrador
        acc += planear(dict(prod, variants={"nodes": [v]}), item)
    return acc

def aplicar_accion(prod, a, loc_default):
    k = a[0]
    if k == "politica":
        r = gql("mutation($p:ID!,$v:[ProductVariantsBulkInput!]!){productVariantsBulkUpdate(productId:$p,variants:$v){userErrors{field message}}}",
                {"p": prod["id"], "v": [{"id": a[2], "inventoryPolicy": "DENY"}]}); revisar(r, "productVariantsBulkUpdate")
    elif k == "rastrear":
        r = gql("mutation($i:ID!){inventoryItemUpdate(id:$i,input:{tracked:true}){userErrors{field message}}}", {"i": a[2]}); revisar(r, "inventoryItemUpdate")
    elif k == "cantidad":
        loc, actual = a[3] or loc_default, a[5]
        if not a[3]:
            r = gql('mutation($i:ID!,$l:ID!){inventoryActivate(inventoryItemId:$i,locationId:$l) @idempotent(key:"%s"){userErrors{field message}}}' % uuid.uuid4(),
                    {"i": a[2], "l": loc}); revisar(r, "inventoryActivate")
            actual = 0
        r = gql('mutation($in:InventorySetQuantitiesInput!){inventorySetQuantities(input:$in) @idempotent(key:"%s"){userErrors{field message code}}}' % uuid.uuid4(),
                {"in": {"name": "available", "reason": "correction",
                        "quantities": [{"inventoryItemId": a[2], "locationId": loc, "quantity": a[4], "changeFromQuantity": actual or 0}]}}); revisar(r, "inventorySetQuantities")
    elif k == "precio" and ACTUALIZAR_PRECIOS:
        r = gql("mutation($p:ID!,$v:[ProductVariantsBulkInput!]!){productVariantsBulkUpdate(productId:$p,variants:$v){userErrors{field message}}}",
                {"p": prod["id"], "v": [{"id": a[2], "price": "%.2f" % a[3]}]}); revisar(r, "productVariantsBulkUpdate")
    elif k == "borrador":
        r = gql("mutation($i:ID!){productUpdate(input:{id:$i,status:DRAFT}){userErrors{field message}}}", {"i": prod["id"]}); revisar(r, "productUpdate")

def sincronizar(aplicar, solo=None):
    cat = leer("catalog.json", {"items": {}})["items"]; mapa = leer("mapa.json", {})
    if not mapa: raise SystemExit("Falta mapa.json: corre primero --emparejar.")
    shop = productos_shopify()
    loc = gql("{locations(first:5){nodes{id isActive}}}")["locations"]["nodes"]
    loc_default = next((l["id"] for l in loc if l["isActive"]), None)
    total = cambios = 0; fallas = []
    for pid, m in mapa.items():
        if solo and solo not in slugs_de(m): continue
        if pid not in shop: print("AVISO: el producto '%s' ya no existe en Shopify" % m["titulo"]); continue
        if m.get("variantes"):
            acciones = planear_por_variante(shop[pid], m["variantes"], cat)
        else:
            item = cat.get(m["slug"])
            if not item: print("AVISO: sin datos de Vivri para '%s' (corre sync_vivri.py)" % m["titulo"]); continue
            acciones = planear(shop[pid], item)
        for a in acciones:
            if pid in fallas: break
            total += 1
            if a[0] == "aviso": print("  [aviso] %s · %s" % (m["titulo"], a[1])); continue
            if a[0] == "precio" and not ACTUALIZAR_PRECIOS: print("  [precio, solo aviso] %s · %s · %s" % (m["titulo"], a[1], a[4])); continue
            desc = a[-1]; cambios += 1
            print("  [%s] %s · %s" % ("APLICADO" if aplicar else "SIMULACIÓN", m["titulo"], (a[1] + ": " if a[0] != "borrador" else "") + desc))
            if aplicar:
                try: aplicar_accion(shop[pid], a, loc_default)
                except SystemExit as e:
                    print("  [ERROR] %s · %s (se salta esta pieza)" % (m["titulo"], e)); fallas.append(pid)
    print("%s: %d cambios %s." % ("Listo" if aplicar else "Simulación terminada", cambios, "aplicados" if aplicar else "propuestos (no se tocó la tienda)"))
    if fallas:
        print("ERROR: %d piezas no se pudieron actualizar (ver [ERROR] arriba)." % len(fallas)); sys.exit(1)

if __name__ == "__main__":
    a = sys.argv[1:]
    if "--emparejar" in a: emparejar()
    elif "--sincronizar" in a: sincronizar("--aplicar" in a, a[a.index("--solo") + 1] if "--solo" in a else None)
    else: print(__doc__)
