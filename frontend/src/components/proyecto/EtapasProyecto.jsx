import { useState } from 'react'
import { crearEtapas, actualizarEtapa, eliminarEtapa } from '../../api/proyectos'

const ESTADOS = [
  { valor: 'PENDIENTE', etiqueta: 'Pendiente', icono: '○', clase: 'bg-gray-100 text-gray-500 border-gray-300' },
  { valor: 'EN_PROGRESO', etiqueta: 'En progreso', icono: '◐', clase: 'bg-primary/10 text-primary border-primary/40' },
  { valor: 'COMPLETADA', etiqueta: 'Completada', icono: '✓', clase: 'bg-green-100 text-green-700 border-green-400' },
]
const ESTADO = Object.fromEntries(ESTADOS.map((e) => [e.valor, e]))

function fecha(iso) {
  return new Date(iso).toLocaleDateString('es-CL', { day: 'numeric', month: 'short' })
}

// Etapas de un proyecto de Fabricación. El admin las arma y cambia su estado
// (el avance del proyecto se calcula solo: una etapa en progreso cuenta
// media); el cliente solo las ve.
export default function EtapasProyecto({ trabajo, esAdmin, onTrabajoActualizado }) {
  const etapas = trabajo.etapas || []
  const [nuevas, setNuevas] = useState('')
  const [ocupado, setOcupado] = useState(false)
  const [editandoOrden, setEditandoOrden] = useState(false)

  if (!esAdmin && etapas.length === 0) return null

  const completadas = etapas.filter((e) => e.estado === 'COMPLETADA').length

  async function ejecutar(peticion) {
    setOcupado(true)
    try {
      const res = await peticion()
      onTrabajoActualizado?.(res.data)
      return true
    } catch (err) {
      alert(err.response?.data?.error || 'No se pudo guardar el cambio de la etapa')
      return false
    } finally {
      setOcupado(false)
    }
  }

  async function agregar() {
    const nombres = nuevas.split('\n').map((n) => n.trim()).filter(Boolean)
    if (!nombres.length) return
    if (await ejecutar(() => crearEtapas(trabajo.id, nombres))) setNuevas('')
  }

  function renombrar(etapa) {
    const nombre = prompt('Nuevo nombre de la etapa', etapa.nombre)
    if (nombre && nombre.trim() && nombre.trim() !== etapa.nombre) {
      ejecutar(() => actualizarEtapa(trabajo.id, etapa.id, { nombre: nombre.trim() }))
    }
  }

  function borrar(etapa) {
    if (!confirm(`¿Eliminar la etapa "${etapa.nombre}"?`)) return
    ejecutar(() => eliminarEtapa(trabajo.id, etapa.id))
  }

  return (
    <div className="mb-3 border rounded-lg p-3 bg-white">
      <div className="flex items-center justify-between gap-2 mb-2">
        <p className="text-xs font-bold text-dark uppercase tracking-wide">Etapas del proyecto</p>
        {etapas.length > 0 && (
          <span className="text-xs text-gray-500">
            {completadas} de {etapas.length} · <b className="text-dark">{trabajo.avance}%</b>
          </span>
        )}
      </div>

      {etapas.length > 0 && (
        <div className="h-2 rounded-full bg-gray-100 overflow-hidden mb-3">
          <div
            className="h-full bg-green-600 transition-all"
            style={{ width: `${trabajo.avance}%` }}
          />
        </div>
      )}

      {etapas.length === 0 && esAdmin && (
        <p className="text-xs text-gray-500 mb-2">
          Divide el proyecto en etapas para que tú y el cliente vean en qué va. El avance se calcula solo
          (una etapa en progreso cuenta como media).
        </p>
      )}

      <ol className="flex flex-col gap-1.5">
        {etapas.map((etapa, i) => {
          const estado = ESTADO[etapa.estado]
          return (
            <li key={etapa.id} className="flex items-start gap-2 text-sm">
              <span
                className={`w-6 h-6 shrink-0 rounded-full border flex items-center justify-center text-xs font-bold ${estado.clase}`}
                title={estado.etiqueta}
              >
                {estado.icono}
              </span>
              {/* Nombre completo: los largos pasan a la línea siguiente en vez de cortarse. */}
              <span className={`flex-1 min-w-0 pt-0.5 break-words ${etapa.estado === 'COMPLETADA' ? 'text-gray-500' : 'text-dark'}`}>
                {etapa.nombre}
                {etapa.estado === 'COMPLETADA' && etapa.fecha_completada && (
                  <span className="text-xs text-green-700"> · {fecha(etapa.fecha_completada)}</span>
                )}
                {!esAdmin && etapa.estado === 'EN_PROGRESO' && (
                  <span className="text-xs text-primary font-medium"> · en curso</span>
                )}
              </span>

              {esAdmin && (
                <span className="flex items-center gap-1 shrink-0">
                  {editandoOrden ? (
                    <>
                      <button
                        type="button" disabled={ocupado || i === 0}
                        onClick={() => ejecutar(() => actualizarEtapa(trabajo.id, etapa.id, { mover: 'arriba' }))}
                        className="w-6 h-6 rounded border text-xs disabled:opacity-30" aria-label="Subir"
                      >↑</button>
                      <button
                        type="button" disabled={ocupado || i === etapas.length - 1}
                        onClick={() => ejecutar(() => actualizarEtapa(trabajo.id, etapa.id, { mover: 'abajo' }))}
                        className="w-6 h-6 rounded border text-xs disabled:opacity-30" aria-label="Bajar"
                      >↓</button>
                      <button
                        type="button" disabled={ocupado} onClick={() => renombrar(etapa)}
                        className="w-6 h-6 rounded border text-xs" aria-label="Renombrar"
                      >✏️</button>
                      <button
                        type="button" disabled={ocupado} onClick={() => borrar(etapa)}
                        className="w-6 h-6 rounded border text-xs text-danger" aria-label="Eliminar"
                      >🗑</button>
                    </>
                  ) : (
                    <select
                      value={etapa.estado}
                      disabled={ocupado}
                      onChange={(e) => ejecutar(() => actualizarEtapa(trabajo.id, etapa.id, { estado: e.target.value }))}
                      className={`border rounded px-1.5 py-0.5 text-xs ${estado.clase}`}
                    >
                      {ESTADOS.map((e) => (
                        <option key={e.valor} value={e.valor}>{e.etiqueta}</option>
                      ))}
                    </select>
                  )}
                </span>
              )}
            </li>
          )
        })}
      </ol>

      {esAdmin && (
        <div className="mt-3 pt-3 border-t">
          <textarea
            value={nuevas}
            onChange={(e) => setNuevas(e.target.value)}
            rows={etapas.length ? 1 : 3}
            placeholder={etapas.length ? 'Nueva etapa' : 'Una etapa por línea, ej.:\nDesarme y diagnóstico\nChasis y suspensión'}
            className="w-full border rounded p-2 text-sm resize-y"
          />
          <div className="flex justify-between items-center mt-1">
            {etapas.length > 0 ? (
              <button
                type="button"
                onClick={() => setEditandoOrden(!editandoOrden)}
                className="text-xs text-primary hover:underline"
              >
                {editandoOrden ? '✓ Listo' : '✏️ Ordenar / renombrar / quitar'}
              </button>
            ) : <span />}
            <button
              type="button"
              onClick={agregar}
              disabled={ocupado || !nuevas.trim()}
              className="text-xs bg-dark text-white px-3 py-1.5 rounded hover:bg-dark-soft disabled:opacity-40"
            >
              + Agregar etapa{nuevas.includes('\n') ? 's' : ''}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
