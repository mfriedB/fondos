"""Actualiza cpi.xlsx (CPI-U de EE.UU., All items, sin desestacionalizar, 1982-84=100).

Alimenta la solapa "Calculadora Costo de Oportunidad" de patrimonio.html.

Fuente oficial: Bureau of Labor Statistics, serie CUUR0000SA0. Se lee la API
publica de BLS (v1, sin clave) y, si no responde (tiene un limite diario por
IP), el CSV de FRED (serie CPIAUCNS, que republica el mismo dato de BLS).

Reglas:
  - Solo se agregan meses nuevos al final; los meses ya cargados no se tocan.
  - Antes de escribir se controla que la fuente coincida con los ultimos meses
    del archivo. Si no coincide, el script falla y no se escribe nada.
  - Si BLS no publico un mes (pasa con oct-25, por el cierre del gobierno de
    EE.UU.), ese mes se completa con la media geometrica de sus vecinos, el
    mismo criterio que ya usa el archivo.

Uso:
  python scripts/actualizar-cpi.py            # actualiza cpi.xlsx
  python scripts/actualizar-cpi.py --probar   # solo lee la fuente y muestra
  python scripts/actualizar-cpi.py --valores 2026-07=333.918,2026-08=334.980
                                              # carga a mano valores ya verificados
"""
import csv
import io
import json
import math
import sys
import urllib.request
from datetime import date

import openpyxl
from openpyxl.comments import Comment

ARCHIVO = 'cpi.xlsx'
MESES = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio',
         'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']
TOLERANCIA = 0.002


def http_get(url, data=None):
    headers = {'User-Agent': 'Mozilla/5.0 (actualizar-cpi)'}
    if data is not None:
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode('utf-8')


def leer_bls(desde):
    hoy = date.today().year
    body = json.dumps({'seriesid': ['CUUR0000SA0'],
                       'startyear': str(desde), 'endyear': str(hoy)}).encode()
    j = json.loads(http_get('https://api.bls.gov/publicAPI/v1/timeseries/data/', body))
    if j.get('status') != 'REQUEST_SUCCEEDED':
        raise RuntimeError('BLS: ' + ' '.join(j.get('message') or [j.get('status', '?')]))
    out = {}
    for d in j['Results']['series'][0]['data']:
        per = d.get('period', '')
        if not per.startswith('M') or per == 'M13':
            continue
        try:
            v = float(d['value'])
        except (TypeError, ValueError):
            continue          # meses no publicados vienen con "-"
        out[(int(d['year']), int(per[1:]))] = v
    return out


def leer_fred(desde):
    txt = http_get('https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCNS&cosd=%d-01-01' % desde)
    out = {}
    for fila in csv.DictReader(io.StringIO(txt)):
        fecha = fila.get('observation_date') or fila.get('DATE')
        try:
            v = float(fila['CPIAUCNS'])
        except (TypeError, ValueError, KeyError):
            continue
        out[(int(fecha[:4]), int(fecha[5:7]))] = v
    return out


def leer_fuente(desde):
    try:
        datos = leer_bls(desde)
        if datos:
            return datos, 'BLS'
    except Exception as e:  # noqa: BLE001
        print('No se pudo leer BLS (%s); se prueba FRED.' % e)
    return leer_fred(desde), 'FRED'


def mes_siguiente(a, m):
    return (a + 1, 1) if m == 12 else (a, m + 1)


def actualizar(fuente, origen, escribir=True):
    wb = openpyxl.load_workbook(ARCHIVO)
    ws = wb['CPI Mensual'] if 'CPI Mensual' in wb.sheetnames else wb.worksheets[0]
    wbv = openpyxl.load_workbook(ARCHIVO, data_only=True)
    wsv = wbv[ws.title]

    actuales = {}
    ultima_fila = 1
    for fila in range(2, ws.max_row + 1):
        anio, mes = ws.cell(fila, 1).value, ws.cell(fila, 2).value
        if anio is None or mes is None:
            continue
        valor = wsv.cell(fila, 3).value
        actuales[(int(anio), MESES.index(str(mes).strip()) + 1)] = valor
        ultima_fila = fila
    ultimo = max(actuales)

    # Control: la fuente tiene que coincidir con los meses que ya estan cargados
    comparados = 0
    for k in sorted(actuales)[-12:]:
        if k in fuente and isinstance(actuales[k], (int, float)):
            if abs(fuente[k] - actuales[k]) > TOLERANCIA:
                raise SystemExit('%s no coincide con cpi.xlsx en %d-%02d: %s vs %s. No se escribe nada.'
                                 % (origen, k[0], k[1], fuente[k], actuales[k]))
            comparados += 1
    if comparados < 3:
        raise SystemExit('%s no tiene suficientes meses en comun con cpi.xlsx para validar.' % origen)

    # Meses nuevos, en orden y sin huecos
    nuevos = []
    k = mes_siguiente(*ultimo)
    ultimo_fuente = max(fuente)
    previo = actuales[ultimo]
    while k <= ultimo_fuente:
        if k in fuente:
            nuevos.append((k, fuente[k], None))
            previo = fuente[k]
        else:
            sig = mes_siguiente(*k)
            if sig not in fuente:
                break         # el hueco esta al final: se espera a que se publique
            v = math.sqrt(previo * fuente[sig])
            nuevos.append((k, v, 'Mes no publicado por %s: media geométrica del mes anterior y el siguiente.' % origen))
            previo = v
        k = mes_siguiente(*k)

    if not nuevos:
        print('cpi.xlsx ya está al día (último mes: %d-%02d).' % ultimo)
        return False
    for (a, m), v, nota in nuevos:
        print('  %d-%02d  %.3f%s' % (a, m, v, '  (interpolado)' if nota else ''))
    if not escribir:
        return False

    # openpyxl no guarda el resultado de las formulas, y la pagina lee el
    # valor ya calculado: las formulas (oct-25) se fijan como numero.
    for fila in range(2, ws.max_row + 1):
        c = ws.cell(fila, 3)
        if isinstance(c.value, str) and c.value.startswith('='):
            calc = wsv.cell(fila, 3).value
            if not isinstance(calc, (int, float)):
                raise SystemExit('La fila %d de cpi.xlsx tiene una fórmula sin valor calculado.' % fila)
            c.comment = Comment('Mes no publicado por BLS: media geométrica del mes anterior y el siguiente (antes fórmula %s).' % c.value, 'actualizar-cpi')
            c.value = calc

    estilo = [ws.cell(ultima_fila, c) for c in range(1, 4)]
    for (a, m), v, nota in nuevos:
        ultima_fila += 1
        for c, val in enumerate([a, MESES[m - 1], round(v, 3) if not nota else v], start=1):
            celda = ws.cell(ultima_fila, c, val)
            celda._style = estilo[c - 1]._style
        if nota:
            ws.cell(ultima_fila, 3).comment = Comment(nota, 'actualizar-cpi')
    wb.save(ARCHIVO)
    print('cpi.xlsx actualizado con %d mes(es) de %s.' % (len(nuevos), origen))
    return True


def main():
    args = sys.argv[1:]
    desde = date.today().year - 2
    if '--valores' in args:
        crudo = args[args.index('--valores') + 1]
        fuente = {}
        for par in crudo.split(','):
            ym, v = par.split('=')
            fuente[(int(ym[:4]), int(ym[5:7]))] = float(v)
        # para validar contra lo cargado se suman los meses que ya estan en el archivo
        wb = openpyxl.load_workbook(ARCHIVO, data_only=True)
        ws = wb.worksheets[0]
        for fila in ws.iter_rows(min_row=2, values_only=True):
            if fila[0] is not None and isinstance(fila[2], (int, float)):
                fuente.setdefault((int(fila[0]), MESES.index(str(fila[1]).strip()) + 1), fila[2])
        actualizar(fuente, 'carga manual')
        return
    fuente, origen = leer_fuente(desde)
    actualizar(fuente, origen, escribir='--probar' not in args)


if __name__ == '__main__':
    main()
