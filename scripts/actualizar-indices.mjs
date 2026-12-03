// Actualiza indices.json: los indices y tasas del BCRA con los que la solapa
// "Reinversion de cupones" ajusta los pagos futuros que 1816 calculo con el
// dato del dia en que se bajo el calendario.
//
//   - A3500: tipo de cambio mayorista de referencia (Com. A 3500)  -> dolar linked
//   - CER y UVA                                                    -> CER / UVA
//   - TAMAR y BADLAR de bancos privados (% nominal anual)          -> tasa variable
//
// Fuente: API de estadisticas monetarias del BCRA (v4.0). Datos publicos.
// Si una serie falla o devuelve algo raro, se conserva la que ya habia:
// nunca se pisa un dato bueno con uno malo.
//
// Uso: node scripts/actualizar-indices.mjs [--probar]

import { readFile, writeFile } from 'node:fs/promises';

const ARCHIVO = 'indices.json';
const PROBAR = process.argv.includes('--probar');
const DIAS_HISTORIA = 400;
const BCRA = 'https://api.bcra.gob.ar/estadisticas/v4.0/monetarias';

// clave -> id de variable del BCRA, descripcion esperada y rango razonable del valor
const SERIES = {
  a3500:  { id: 5,  desc: 'tipo de cambio mayorista de referencia', min: 100, max: 100000 },
  cer:    { id: 30, desc: 'coeficiente de estabilizaci',           min: 100, max: 100000 },
  uva:    { id: 31, desc: 'unidad de valor adquisitivo',            min: 100, max: 1000000 },
  badlar: { id: 7,  desc: 'badlar de bancos privados',              min: 1,   max: 300 },
  tamar:  { id: 44, desc: 'tamar de bancos privados',               min: 1,   max: 300 },
};

async function traerJson(url){
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), 30000);
  try{
    const r = await fetch(url, { signal: ctrl.signal, headers: { accept: 'application/json', 'user-agent': 'calculadora-fondos/indices' } });
    if(!r.ok) throw new Error(`HTTP ${r.status}`);
    return await r.json();
  } finally { clearTimeout(t); }
}

const iso = d => d.toISOString().slice(0, 10);

async function serie(clave, cfg){
  const hasta = new Date();
  const desde = new Date(hasta.getTime() - DIAS_HISTORIA * 86400000);
  const j = await traerJson(`${BCRA}/${cfg.id}?desde=${iso(desde)}&hasta=${iso(new Date(hasta.getTime() + 60 * 86400000))}&limit=3000`);
  const res = (j.results && j.results[0]) || {};
  const det = res.detalle || [];
  const datos = det
    .map(d => [String(d.fecha).slice(0, 10), Number(d.valor)])
    .filter(([f, v]) => /^\d{4}-\d{2}-\d{2}$/.test(f) && Number.isFinite(v))
    .sort((a, b) => a[0] < b[0] ? -1 : 1);
  if(datos.length < 100) throw new Error(`${clave}: solo ${datos.length} datos`);
  for(const [f, v] of datos){
    if(!(v >= cfg.min && v <= cfg.max)) throw new Error(`${clave}: valor fuera de rango el ${f} (${v})`);
  }
  // los indices no pueden saltar mas de 15% de un dato al siguiente; las tasas, 15 puntos
  for(let i = 1; i < datos.length; i++){
    const a = datos[i - 1][1], b = datos[i][1];
    const salto = (clave === 'badlar' || clave === 'tamar') ? Math.abs(b - a) > 15 : Math.abs(b / a - 1) > 0.15;
    if(salto) throw new Error(`${clave}: salto raro el ${datos[i][0]} (${a} -> ${b})`);
  }
  return datos;
}

async function descripciones(){
  try{
    const j = await traerJson(`${BCRA}?limit=5000`);
    return new Map((j.results || []).map(v => [v.idVariable, String(v.descripcion || '').toLowerCase()]));
  } catch(e){ console.warn('No se pudo leer la lista de variables del BCRA:', e.message); return null; }
}

async function main(){
  let previo = { series: {} };
  try{ previo = JSON.parse(await readFile(ARCHIVO, 'utf8')); } catch(e){ /* primera vez */ }

  const desc = await descripciones();
  const out = { actualizado: iso(new Date()), fuente: 'BCRA, API de estadísticas monetarias (v4.0)', series: {} };
  let errores = 0;

  for(const [clave, cfg] of Object.entries(SERIES)){
    try{
      if(desc && desc.has(cfg.id) && !desc.get(cfg.id).includes(cfg.desc)) throw new Error(`${clave}: la variable ${cfg.id} ya no es "${cfg.desc}" (${desc.get(cfg.id)})`);
      const datos = await serie(clave, cfg);
      out.series[clave] = { id: cfg.id, datos };
      console.log(`${clave}: ${datos.length} datos, último ${datos[datos.length - 1].join(' = ')}`);
    } catch(e){
      errores++;
      console.warn(`${clave}: ${e.message}. Se conserva lo anterior.`);
      if(previo.series && previo.series[clave]) out.series[clave] = previo.series[clave];
    }
  }

  if(PROBAR){
    if(errores) { console.error(`${errores} serie(s) con problemas`); process.exitCode = 1; }
    return;
  }
  if(!Object.keys(out.series).length) throw new Error('No hay ninguna serie: no se escribe nada');

  // si ninguna serie cambio, no se toca el archivo (asi no hay commit vacio)
  const sinFecha = o => JSON.stringify(o.series || {});
  if(sinFecha(out) === sinFecha(previo)){ console.log('Sin cambios'); return; }
  await writeFile(ARCHIVO, JSON.stringify(out) + '\n');
  console.log(`${ARCHIVO} actualizado`);
}

main().catch(e => { console.error(e); process.exit(1); });
