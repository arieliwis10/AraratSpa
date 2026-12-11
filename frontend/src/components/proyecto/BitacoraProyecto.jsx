import { useState, useEffect, useMemo, useCallback, useRef } from 'react'
import {
  getBitacora, crearEntradaBitacora, eliminarEntradaBitacora, subirArchivoADrive,
} from '../../api/proyectos'
import MiniaturaDrive from './MiniaturaDrive'
import VisorArchivoDrive from './VisorArchivoDrive'
import Spinner from '../Spinner'
import { prepararArchivos } from '../../utils/convertirImagenes'

const POR_PAGINA = 10

function formatearTamano(bytes) {
  if (!bytes) return ''
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`
  return `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`
}

function formatearFecha(iso) {
  return new Date(iso).toLocaleString('es-CL', { dateStyle: 'medium', timeStyle: 'short' })
}

function liberarPrevia(item) {
  if (item.previa) URL.revokeObjectURL(item.previa)
}

function tipoDeArchivo(file) {
  if (file.type.startsWith('image/')) return 'IMAGEN'
  if (file.type.startsWith('video/')) return 'VIDEO'
  return 'ARCHIVO'
}

// Archivo elegido para subir, con su vista previa local y el estado de la subida.
function ArchivoPorSubir({ item, onQuitar, bloqueado }) {
  const tipo = tipoDeArchivo(item.file)
  return (
    <div className="relative w-24 shrink-0">
      <div className="w-24 h-24 rounded-lg overflow-hidden border bg-gray-100 flex items-center justify-center">
        {tipo === 'IMAGEN' ? (
          <img src={item.previa} alt={item.file.name} className="w-full h-full object-cover" />
        ) : (
          <span className="text-3xl">{tipo === 'VIDEO' ? '🎬' : '📄'}</span>
        )}
        {item.driveId ? (
          <span className="absolute inset-0 bg-green-600/40 flex items-center justify-center text-white text-2xl">✓</span>
        ) : item.progreso != null && (
          <span className="absolute inset-x-0 bottom-0 h-1.5 bg-black/20">
            <span className="block h-full bg-primary-light" style={{ width: `${Math.round(item.progreso * 100)}%` }} />
          </span>
        )}
        {item.error && (
          <span className="absolute inset-0 bg-danger/50 flex items-center justify-center text-white text-xs font-bold">Error</span>
        )}
      </div>
      <p className="text-[10px] text-gray-500 truncate mt-0.5">{item.file.name}</p>
      <p className="text-[10px] text-gray-400">
        {item.progreso != null && !item.driveId ? `${Math.round(item.progreso * 100)}% · ` : ''}
        {formatearTamano(item.file.size)}
      </p>
      {!bloqueado && (
        <button
          type="button"
          onClick={onQuitar}
          className="absolute -top-2 -right-2 bg-danger text-white rounded-full w-5 h-5 text-xs leading-none flex items-center justify-center"
          aria-label="Quitar archivo"
        >
          ×
        </button>
      )}
    </div>
  )
}

function Entrada({ entrada, esAdmin, usuarioId, onVerArchivo, onEliminar, eliminando }) {
  const delAdmin = entrada.autor_rol === 'ADMIN'
  const nombre = delAdmin ? entrada.autor_nombre : (entrada.responsable_nombre || entrada.autor_nombre)
  const puedeBorrar = esAdmin || entrada.autor === usuarioId

  return (
    <li className="relative pl-8">
      <span
        className={`absolute left-0 top-0 w-6 h-6 rounded-full flex items-center justify-center text-[11px] font-bold text-white ${
          delAdmin ? 'bg-dark' : 'bg-primary-light'
        }`}
      >
        {(nombre || '?').charAt(0).toUpperCase()}
      </span>
      <div className={`rounded-lg p-3 border ${entrada.interna ? 'bg-amber-50 border-amber-300' : 'bg-white'}`}>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 mb-1">
          <span className="text-sm font-medium text-dark">{nombre}</span>
          <span className={`text-[10px] font-bold uppercase rounded px-1.5 py-0.5 ${
            delAdmin ? 'bg-dark text-white' : 'bg-primary/10 text-primary'
          }`}>
            {delAdmin ? 'Ararat' : 'Cliente'}
          </span>
          {entrada.interna && (
            <span className="text-[10px] font-bold uppercase rounded px-1.5 py-0.5 bg-amber-200 text-amber-900">
              🔒 Nota interna
            </span>
          )}
          {entrada.etapa_nombre && (
            <span className="text-[10px] rounded px-1.5 py-0.5 bg-gray-100 text-gray-600 border">
              {entrada.etapa_nombre}
            </span>
          )}
          <span className="text-xs text-gray-400 ml-auto">{formatearFecha(entrada.created_at)}</span>
        </div>

        {entrada.texto && <p className="text-sm text-gray-700 whitespace-pre-wrap break-words">{entrada.texto}</p>}

        {entrada.archivos.length > 0 && (
          <div className="flex flex-wrap gap-2 mt-2">
            {entrada.archivos.map((a) => (
              <MiniaturaDrive key={a.id} archivo={a} onClick={() => onVerArchivo(a)} />
            ))}
          </div>
        )}

        {puedeBorrar && (
          <div className="text-right mt-1">
            <button
              type="button"
              onClick={() => onEliminar(entrada)}
              disabled={eliminando}
              className="text-[11px] text-gray-400 hover:text-danger disabled:opacity-50"
            >
              {eliminando ? 'Eliminando...' : 'Eliminar'}
            </button>
          </div>
        )}
      </div>
    </li>
  )
}

/**
 * Bitácora de un proyecto de Fabricación: línea de tiempo con texto, fotos,
 * videos y documentos del cliente y de Ararat. Los archivos se suben directo
 * a la carpeta del proyecto en Google Drive.
 */
export default function BitacoraProyecto({ trabajo, esAdmin, usuarioId, responsables = [], responsableActivo }) {
  const [entradas, setEntradas] = useState([])
  const [cargando, setCargando] = useState(true)
  const [errorCarga, setErrorCarga] = useState(false)
  const [driveConfigurado, setDriveConfigurado] = useState(true)
  const [carpetaUrl, setCarpetaUrl] = useState(null)
  const [vista, setVista] = useState('bitacora')
  const [mostrar, setMostrar] = useState(POR_PAGINA)

  const [texto, setTexto] = useState('')
  const [porSubir, setPorSubir] = useState([])
  const [etapaId, setEtapaId] = useState('')
  const [interna, setInterna] = useState(false)
  const [enviando, setEnviando] = useState(false)
  const [convirtiendo, setConvirtiendo] = useState(0) // archivos que se están pasando a JPG
  const [eliminandoId, setEliminandoId] = useState(null)
  const [visor, setVisor] = useState(null) // { archivos, indice }

  const pedirBitacora = useCallback((seguirVigente = () => true) => (
    getBitacora(trabajo.id)
      .then(({ data }) => {
        if (!seguirVigente()) return
        setEntradas(data.entradas)
        setDriveConfigurado(data.drive_configurado)
        setCarpetaUrl(data.drive_carpeta_url)
      })
      .catch(() => { if (seguirVigente()) setErrorCarga(true) })
      .finally(() => { if (seguirVigente()) setCargando(false) })
  ), [trabajo.id])

  useEffect(() => {
    let vigente = true
    pedirBitacora(() => vigente)
    return () => { vigente = false }
  }, [pedirBitacora])

  function cargar() {
    setErrorCarga(false)
    pedirBitacora()
  }

  // Libera las vistas previas locales de las fotos elegidas al salir.
  const porSubirRef = useRef(porSubir)
  useEffect(() => { porSubirRef.current = porSubir }, [porSubir])
  useEffect(() => () => porSubirRef.current.forEach(liberarPrevia), [])

  // Avisa si se intenta cerrar la página mientras se suben archivos.
  useEffect(() => {
    if (!enviando) return
    const avisar = (e) => { e.preventDefault(); e.returnValue = '' }
    window.addEventListener('beforeunload', avisar)
    return () => window.removeEventListener('beforeunload', avisar)
  }, [enviando])

  const todosLosArchivos = useMemo(() => entradas.flatMap((e) => e.archivos), [entradas])
  const etapas = trabajo.etapas || []
  const necesitaResponsable = !esAdmin && responsables.length > 0

  async function elegirArchivos(fileList) {
    const elegidos = Array.from(fileList || [])
    if (elegidos.length === 0) return
    // Las fotos HEIC (iPhone) y otros formatos raros se pasan a JPG para que se vean en Drive.
    setConvirtiendo((n) => n + elegidos.length)
    let archivos
    try {
      archivos = await prepararArchivos(elegidos)
    } finally {
      setConvirtiendo((n) => n - elegidos.length)
    }
    const nuevos = archivos.map((file) => ({
      clave: `${file.name}-${file.size}-${file.lastModified}-${Math.random()}`,
      file,
      previa: file.type.startsWith('image/') ? URL.createObjectURL(file) : null,
      progreso: null,
      driveId: null,
      error: false,
    }))
    setPorSubir((prev) => [...prev, ...nuevos])
  }

  function actualizarItem(clave, cambios) {
    setPorSubir((prev) => prev.map((p) => (p.clave === clave ? { ...p, ...cambios } : p)))
  }

  async function publicar() {
    if (!texto.trim() && porSubir.length === 0) return
    if (necesitaResponsable && !responsableActivo) {
      alert('Elige arriba quién de tu empresa está escribiendo ("Comentando como").')
      return
    }
    setEnviando(true)
    try {
      // Se suben de a uno; si alguno falla, al reintentar solo se suben los que faltan.
      const ids = []
      for (const item of porSubir) {
        if (item.driveId) {
          ids.push(item.driveId)
          continue
        }
        actualizarItem(item.clave, { progreso: 0, error: false })
        try {
          const driveId = await subirArchivoADrive(trabajo.id, item.file, (p) => actualizarItem(item.clave, { progreso: p }))
          actualizarItem(item.clave, { driveId, progreso: 1 })
          ids.push(driveId)
        } catch (err) {
          actualizarItem(item.clave, { error: true })
          alert(`No se pudo subir "${item.file.name}": ${err.response?.data?.error || err.message}\n\nPuedes tocar "Publicar" de nuevo para reintentar.`)
          return
        }
      }

      const { data } = await crearEntradaBitacora(trabajo.id, {
        texto: texto.trim(),
        archivos: ids,
        etapa: etapaId || null,
        interna: esAdmin && interna,
        responsable: esAdmin ? null : responsableActivo || null,
      })
      setEntradas((prev) => [data, ...prev])
      setTexto('')
      porSubir.forEach(liberarPrevia)
      setPorSubir([])
      setInterna(false)
    } catch (err) {
      alert(err.response?.data?.error || 'No se pudo publicar en la bitácora')
    } finally {
      setEnviando(false)
    }
  }

  async function eliminar(entrada) {
    const conArchivos = entrada.archivos.length
      ? ` y sus ${entrada.archivos.length} archivo(s) (quedan 30 días en la papelera de Drive)`
      : ''
    if (!confirm(`¿Eliminar esta entrada${conArchivos}?`)) return
    setEliminandoId(entrada.id)
    try {
      await eliminarEntradaBitacora(trabajo.id, entrada.id)
      setEntradas((prev) => prev.filter((e) => e.id !== entrada.id))
    } catch (err) {
      alert(err.response?.data?.error || 'No se pudo eliminar la entrada')
    } finally {
      setEliminandoId(null)
    }
  }

  function verArchivo(archivo, lista = todosLosArchivos) {
    setVisor({ archivos: lista, indice: lista.findIndex((a) => a.id === archivo.id) })
  }

  const pestana = (id, etiqueta) => (
    <button
      type="button"
      onClick={() => setVista(id)}
      className={`px-3 py-1.5 text-xs font-medium rounded-md ${
        vista === id ? 'bg-white shadow text-dark' : 'text-gray-500 hover:text-dark'
      }`}
    >
      {etiqueta}
    </button>
  )

  return (
    <div className="mb-3 border rounded-lg bg-gray-50">
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 pt-3">
        <p className="text-xs font-bold text-dark uppercase tracking-wide">Bitácora del proyecto</p>
        <div className="flex items-center gap-2">
          {carpetaUrl && (
            <a
              href={carpetaUrl}
              target="_blank"
              rel="noreferrer"
              className="text-xs text-primary hover:underline whitespace-nowrap"
            >
              📁 Carpeta en Drive ↗
            </a>
          )}
          <button type="button" onClick={cargar} className="text-xs text-primary hover:underline">🔄</button>
        </div>
      </div>

      {/* Nueva entrada */}
      <div className="m-3 bg-white border rounded-lg p-3">
        <textarea
          value={texto}
          onChange={(e) => setTexto(e.target.value)}
          rows={2}
          disabled={enviando}
          placeholder={esAdmin
            ? 'Cuéntale al cliente cómo va el proyecto, o deja una nota interna...'
            : 'Agrega información, ideas, referencias o lo que quieras que sepamos...'}
          className="w-full border rounded p-2 text-sm resize-y disabled:bg-gray-50"
        />

        {porSubir.length > 0 && (
          <div className="flex gap-3 overflow-x-auto py-2">
            {porSubir.map((item) => (
              <ArchivoPorSubir
                key={item.clave}
                item={item}
                bloqueado={enviando}
                onQuitar={() => {
                  liberarPrevia(item)
                  setPorSubir((prev) => prev.filter((p) => p.clave !== item.clave))
                }}
              />
            ))}
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2 mt-2">
          {driveConfigurado ? (
            <label className={`text-xs font-medium border rounded px-3 py-1.5 cursor-pointer hover:bg-gray-50 ${enviando ? 'opacity-50 pointer-events-none' : ''}`}>
              📎 Fotos, videos o documentos
              <input
                type="file"
                multiple
                accept="image/*,.heic,.heif,video/*,.pdf,.doc,.docx,.xls,.xlsx,.dwg,.dxf"
                className="hidden"
                onChange={(e) => { elegirArchivos(e.target.files); e.target.value = '' }}
              />
            </label>
          ) : (
            <span className="text-xs text-gray-400">📎 Adjuntar archivos estará disponible al conectar Google Drive</span>
          )}

          {convirtiendo > 0 && (
            <span className="text-xs text-gray-500 flex items-center gap-1.5">
              <Spinner className="h-3 w-3" /> Preparando imágenes...
            </span>
          )}

          {etapas.length > 0 && (
            <select
              value={etapaId}
              onChange={(e) => setEtapaId(e.target.value)}
              disabled={enviando}
              className="border rounded px-2 py-1.5 text-xs bg-white"
            >
              <option value="">Etapa (opcional)</option>
              {etapas.map((e) => <option key={e.id} value={e.id}>{e.nombre}</option>)}
            </select>
          )}

          {esAdmin && (
            <label className="flex items-center gap-1.5 text-xs text-amber-800 cursor-pointer">
              <input type="checkbox" checked={interna} onChange={(e) => setInterna(e.target.checked)} disabled={enviando} />
              🔒 Nota interna (el cliente no la ve)
            </label>
          )}

          <button
            type="button"
            onClick={publicar}
            disabled={enviando || convirtiendo > 0 || (!texto.trim() && porSubir.length === 0)}
            className="ml-auto bg-primary text-white px-4 py-1.5 rounded text-sm font-medium hover:bg-primary-light disabled:opacity-40 flex items-center gap-2"
          >
            {enviando && <Spinner />}
            {enviando ? (porSubir.some((p) => !p.driveId) ? 'Subiendo...' : 'Publicando...') : 'Publicar'}
          </button>
        </div>
        {necesitaResponsable && !responsableActivo && (
          <p className="text-xs text-danger mt-2">Elige arriba quién eres ("Comentando como") para poder publicar.</p>
        )}
      </div>

      {/* Bitácora / Galería */}
      <div className="px-3 pb-3">
        {todosLosArchivos.length > 0 && (
          <div className="inline-flex bg-gray-200/70 rounded-lg p-0.5 mb-3">
            {pestana('bitacora', `Bitácora (${entradas.length})`)}
            {pestana('galeria', `Galería (${todosLosArchivos.length})`)}
          </div>
        )}

        {cargando ? (
          <p className="text-xs text-gray-400 flex items-center gap-2"><Spinner /> Cargando bitácora...</p>
        ) : errorCarga ? (
          <p className="text-xs text-danger">
            No se pudo cargar la bitácora. <button type="button" onClick={cargar} className="underline">Reintentar</button>
          </p>
        ) : entradas.length === 0 ? (
          <p className="text-xs text-gray-400">Todavía no hay nada en la bitácora. ¡Sube las primeras fotos!</p>
        ) : vista === 'galeria' ? (
          <div className="grid grid-cols-3 sm:grid-cols-4 md:grid-cols-5 gap-2">
            {todosLosArchivos.map((a) => (
              <MiniaturaDrive key={a.id} archivo={a} onClick={() => verArchivo(a)} className="w-full aspect-square" />
            ))}
          </div>
        ) : (
          <>
            <ol className="relative flex flex-col gap-3 before:absolute before:left-3 before:top-2 before:bottom-2 before:w-px before:bg-gray-300">
              {entradas.slice(0, mostrar).map((entrada) => (
                <Entrada
                  key={entrada.id}
                  entrada={entrada}
                  esAdmin={esAdmin}
                  usuarioId={usuarioId}
                  onVerArchivo={(a) => verArchivo(a, entrada.archivos)}
                  onEliminar={eliminar}
                  eliminando={eliminandoId === entrada.id}
                />
              ))}
            </ol>
            {entradas.length > mostrar && (
              <button
                type="button"
                onClick={() => setMostrar((m) => m + POR_PAGINA)}
                className="mt-3 text-xs text-primary font-medium hover:underline"
              >
                Ver entradas anteriores ({entradas.length - mostrar})
              </button>
            )}
          </>
        )}
      </div>

      <VisorArchivoDrive
        archivos={visor?.archivos || []}
        indice={visor?.indice ?? null}
        onCambiar={(indice) => setVisor((v) => ({ ...v, indice }))}
        onClose={() => setVisor(null)}
      />
    </div>
  )
}
