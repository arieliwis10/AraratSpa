import { useState, useEffect } from 'react'
import {
  getTrabajos, crearTrabajo, actualizarTrabajo, eliminarTrabajo, aprobarTrabajo, marcarCompletado, agregarMaterial,
  editarMaterial, eliminarMaterial,
  getSolicitudesMaterial, hayEnBodega, enviarACompras, agregarComentario, marcarComentariosVistos,
  actualizarFoto, eliminarFotoTrabajo, getProductosFlexibles
} from '../../api/maestranza'
import { getUsuarios, getEmpresas } from '../../api/usuarios'
import { CATEGORIAS } from '../../constants/categorias'
import BadgeEstado from '../BadgeEstado'
import CotizacionModal from '../CotizacionModal'
import FormularioTrabajo from '../FormularioTrabajo'
import VisorFoto from '../VisorFoto'
import Spinner from '../Spinner'
import { EtiquetaCotizacion } from '../EstadoCotizacionTrabajo'
import { claseTarjetaCotizacion } from '../../utils/estadoCotizacion'
import { MESES, TODOS_LOS_MESES, mesActualISO, nombreMes, anosDisponibles, coincideMes } from '../../utils/meses'
import FichaFlexible from '../FichaFlexible'
import ResumenFlexible from '../ResumenFlexible'
import PapeleraTrabajos from './PapeleraTrabajos'
import ProyectoFabricacion from '../proyecto/ProyectoFabricacion'
import { esProyectoFabricacion, etapaActual } from '../../utils/proyectoFabricacion'
import { useAuth } from '../../context/AuthContext'
import { prepararArchivos, ACEPTA_IMAGENES } from '../../utils/convertirImagenes'

// Categorías que en el flujo del cliente usan el formulario simple (descripción + fotos).
// Ferretería (INSUMOS/REPUESTOS) usa un carrito de catálogo aparte, no este formulario.
const CATEGORIAS_FORMULARIO = CATEGORIAS.filter(
  (c) => c.valor !== 'INSUMOS' && c.valor !== 'REPUESTOS'
)

function formatearFecha(iso) {
  return new Date(iso).toLocaleString('es-CL', { dateStyle: 'short', timeStyle: 'short' })
}

// Fechas de creación y término (avance al 100%) del trabajo; solo se muestran en el panel admin.
function FechasTrabajo({ trabajo }) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-0.5 text-xs text-gray-500 mt-1">
      <span>📅 Creado: {formatearFecha(trabajo.created_at)}</span>
      {trabajo.fecha_termino && (
        <span className="text-green-700">🏁 Terminado: {formatearFecha(trabajo.fecha_termino)}</span>
      )}
    </div>
  )
}

// Solo en Flexibles hidráulicos: resumen con precios + edición de la ficha
// con el mismo formulario que usan los trabajadores.
function FichaFlexibleAdmin({ trabajo, productos, onGuardado }) {
  const [editando, setEditando] = useState(false)
  if (trabajo.categoria !== 'FLEXIBLES') return null

  return (
    <div className="mb-3">
      <ResumenFlexible detalle={trabajo.detalle_flexible} />
      {editando ? (
        <>
          <FichaFlexible
            trabajo={trabajo}
            productos={productos}
            onGuardado={() => {
              setEditando(false)
              onGuardado()
            }}
          />
          <button type="button" onClick={() => setEditando(false)} className="text-xs text-gray-500 hover:underline">
            Cancelar edición de la ficha
          </button>
        </>
      ) : (
        <button
          type="button"
          onClick={() => setEditando(true)}
          className="text-xs font-medium text-primary hover:underline"
        >
          {trabajo.detalle_flexible ? '✏️ Editar ficha del flexible' : '+ Cargar ficha del flexible'}
        </button>
      )}
    </div>
  )
}

// Descripción con edición en línea, para los trabajos de la carpeta Terminados
// (los activos la editan en el panel "Actualizar / asignar / materiales").
function DescripcionEditable({ trabajo, onGuardado }) {
  const [editando, setEditando] = useState(false)
  const [texto, setTexto] = useState('')
  const [guardando, setGuardando] = useState(false)

  async function guardar() {
    const descripcion = texto.trim()
    if (!descripcion) {
      alert('La descripción no puede quedar vacía')
      return
    }
    setGuardando(true)
    try {
      await actualizarTrabajo(trabajo.id, { descripcion })
      setEditando(false)
      onGuardado()
    } catch {
      alert('Error al guardar la descripción')
    } finally {
      setGuardando(false)
    }
  }

  if (!editando) {
    return (
      <div className="mb-2">
        <p className="text-sm text-gray-600">{trabajo.descripcion}</p>
        <button
          type="button"
          onClick={() => {
            setTexto(trabajo.descripcion || '')
            setEditando(true)
          }}
          className="text-xs font-medium text-primary hover:underline"
        >
          ✏️ Editar descripción
        </button>
      </div>
    )
  }

  return (
    <div className="mb-2">
      <textarea
        value={texto}
        onChange={(e) => setTexto(e.target.value)}
        rows={3}
        className="w-full border rounded p-2 text-sm"
      />
      <div className="flex gap-2 mt-1">
        <button
          type="button"
          onClick={guardar}
          disabled={guardando}
          className="bg-primary text-white px-3 py-1.5 rounded text-xs font-medium hover:bg-primary-light disabled:opacity-60 flex items-center gap-1.5"
        >
          {guardando && <Spinner className="h-3 w-3" />}
          {guardando ? 'Guardando...' : 'Guardar descripción'}
        </button>
        <button
          type="button"
          onClick={() => setEditando(false)}
          disabled={guardando}
          className="bg-dark/10 text-dark px-3 py-1.5 rounded text-xs hover:bg-dark/20 disabled:opacity-60"
        >
          Cancelar
        </button>
      </div>
    </div>
  )
}

function FormularioMaterialAdmin({ trabajoId, onAgregar }) {
  const [nombre, setNombre] = useState('')
  const [cantidad, setCantidad] = useState('')
  const [enviando, setEnviando] = useState(false)

  async function handleAgregar() {
    if (!nombre || !cantidad) return
    setEnviando(true)
    try {
      await onAgregar(trabajoId, { nombre, cantidad })
      setNombre('')
      setCantidad('')
    } finally {
      setEnviando(false)
    }
  }

  return (
    <div className="border rounded p-2 bg-gray-50 mb-3">
      <label className="block text-xs font-medium mb-1 text-dark">Agregar material usado</label>
      <div className="grid grid-cols-2 gap-2">
        <input
          placeholder="Nombre"
          value={nombre}
          onChange={(e) => setNombre(e.target.value)}
          className="border rounded p-2 text-sm"
        />
        <input
          placeholder="Cantidad (ej: 5 m, 2 kg, 3 planchas)"
          value={cantidad}
          onChange={(e) => setCantidad(e.target.value)}
          className="border rounded p-2 text-sm"
        />
      </div>
      <button
        type="button"
        onClick={handleAgregar}
        disabled={enviando}
        className="mt-2 text-xs bg-dark text-white px-3 py-1.5 rounded hover:bg-dark-soft disabled:opacity-50"
      >
        {enviando ? 'Agregando...' : '+ Agregar material'}
      </button>
    </div>
  )
}

function ListaMateriales({ trabajoId, materiales, onEditar, onEliminar }) {
  const [editandoId, setEditandoId] = useState(null)
  const [form, setForm] = useState({ nombre: '', cantidad: '' })
  const [guardando, setGuardando] = useState(false)
  const [eliminandoId, setEliminandoId] = useState(null)

  if (!materiales?.length) return null

  function abrirEdicion(mat) {
    setEditandoId(mat.id)
    setForm({ nombre: mat.nombre, cantidad: mat.cantidad })
  }

  async function guardar(materialId) {
    if (!form.nombre || !form.cantidad) return
    setGuardando(true)
    try {
      await onEditar(trabajoId, materialId, form)
      setEditandoId(null)
    } finally {
      setGuardando(false)
    }
  }

  async function eliminar(materialId) {
    if (!confirm('¿Eliminar este material?')) return
    setEliminandoId(materialId)
    try {
      await onEliminar(trabajoId, materialId)
    } finally {
      setEliminandoId(null)
    }
  }

  return (
    <div className="mb-3 border rounded p-2 bg-gray-50">
      <p className="text-xs font-bold text-dark mb-1">Materiales usados:</p>
      <ul className="text-xs text-gray-600 flex flex-col gap-1.5">
        {materiales.map((mat) => (
          <li key={mat.id}>
            {editandoId === mat.id ? (
              <div className="flex gap-1.5 items-center flex-wrap bg-white border rounded p-1.5">
                <input
                  placeholder="Nombre"
                  value={form.nombre}
                  onChange={(e) => setForm({ ...form, nombre: e.target.value })}
                  className="border rounded p-1 text-xs w-24 flex-1 min-w-[6rem]"
                />
                <input
                  placeholder="Cantidad"
                  value={form.cantidad}
                  onChange={(e) => setForm({ ...form, cantidad: e.target.value })}
                  className="border rounded p-1 text-xs w-24 flex-1 min-w-[6rem]"
                />
                <button
                  type="button"
                  onClick={() => guardar(mat.id)}
                  disabled={guardando}
                  className="text-primary text-xs font-medium hover:underline disabled:opacity-50"
                >
                  {guardando ? 'Guardando...' : 'Guardar'}
                </button>
                <button
                  type="button"
                  onClick={() => setEditandoId(null)}
                  className="text-gray-400 text-xs hover:underline"
                >
                  Cancelar
                </button>
              </div>
            ) : (
              <div className="flex justify-between items-center gap-2">
                <span className="truncate">• {mat.nombre} — {mat.cantidad}</span>
                <span className="flex gap-2 shrink-0">
                  <button
                    type="button"
                    onClick={() => abrirEdicion(mat)}
                    className="text-primary text-xs font-medium hover:underline"
                  >
                    ✏️ Editar
                  </button>
                  <button
                    type="button"
                    onClick={() => eliminar(mat.id)}
                    disabled={eliminandoId === mat.id}
                    className="text-danger text-xs font-medium hover:underline disabled:opacity-50"
                  >
                    {eliminandoId === mat.id ? 'Eliminando...' : '🗑 Eliminar'}
                  </button>
                </span>
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}

function GaleriaFotosAdmin({ trabajo, subiendo, onSubir, onEliminar, onVerFoto }) {
  return (
    <div className="mb-3">
      {trabajo.fotos?.length > 0 && (
        <div className="flex flex-wrap gap-2 mb-2">
          {trabajo.fotos.map((f) => (
            <div key={f.id} className="relative">
              <img
                src={f.imagen}
                alt="evidencia"
                onClick={() => onVerFoto(f.imagen)}
                className="w-20 h-20 object-cover rounded border cursor-pointer"
              />
              <button
                type="button"
                onClick={() => onEliminar(trabajo.id, f.id)}
                disabled={subiendo === trabajo.id}
                className="absolute -top-2 -right-2 bg-danger text-white rounded-full w-5 h-5 text-xs leading-none flex items-center justify-center"
                aria-label="Quitar foto"
              >
                ×
              </button>
            </div>
          ))}
        </div>
      )}
      <label
        htmlFor={`admin-foto-input-${trabajo.id}`}
        className="inline-block text-xs font-medium text-primary cursor-pointer hover:underline"
      >
        📷 {trabajo.fotos?.length > 0 ? 'Agregar más fotos' : 'Agregar fotos'}
      </label>
      <input
        id={`admin-foto-input-${trabajo.id}`}
        type="file"
        accept={ACEPTA_IMAGENES}
        multiple
        onChange={(e) => onSubir(trabajo.id, e.target.files)}
        disabled={subiendo === trabajo.id}
        className="hidden"
      />
      {subiendo === trabajo.id && <p className="text-xs text-gray-400 mt-1">Subiendo...</p>}
    </div>
  )
}

export default function AdminMaestranza({ onActualizarPendientes }) {
  const { usuario } = useAuth()
  const [trabajos, setTrabajos] = useState([])
  const [empresas, setEmpresas] = useState([])
  const [usuarios, setUsuarios] = useState([])
  const [trabajadores, setTrabajadores] = useState([])
  const [productosFlexibles, setProductosFlexibles] = useState([])
  const [filtroEmpresa, setFiltroEmpresa] = useState('')
  const [editando, setEditando] = useState(null)
  const [nuevoMaterial, setNuevoMaterial] = useState({ nombre: '', cantidad: '' })
  const [cargando, setCargando] = useState(true)
  const [solicitudesRevision, setSolicitudesRevision] = useState([])
  const [comentarioTexto, setComentarioTexto] = useState({})
  const [enviandoComentario, setEnviandoComentario] = useState(null)
  const [mostrarHistorial, setMostrarHistorial] = useState(false)
  const [mesFiltro, setMesFiltro] = useState(mesActualISO())
  const [expandido, setExpandido] = useState({})
  const [cotizando, setCotizando] = useState(null)
  const [trabajadorSeleccionado, setTrabajadorSeleccionado] = useState({})
  const [mostrarSinAsignar, setMostrarSinAsignar] = useState(true)
  const [eliminando, setEliminando] = useState(null)
  // Sube cada vez que un trabajo va a la papelera, para que esta se recargue.
  const [versionPapelera, setVersionPapelera] = useState(0)
  const [mostrarNuevoTrabajo, setMostrarNuevoTrabajo] = useState(false)
  const [empresaNuevoTrabajo, setEmpresaNuevoTrabajo] = useState('')
  const [clienteNuevoTrabajo, setClienteNuevoTrabajo] = useState('')
  const [categoriaNuevoTrabajo, setCategoriaNuevoTrabajo] = useState(null)
  const [subiendoFoto, setSubiendoFoto] = useState(null)
  const [fotoAmpliada, setFotoAmpliada] = useState(null)
  const [aprobando, setAprobando] = useState(null)
  const [completando, setCompletando] = useState(false)
  const [guardandoCambios, setGuardandoCambios] = useState(false)

  useEffect(() => {
    cargarEmpresas()
    cargarTrabajadores()
    getProductosFlexibles().then((res) => setProductosFlexibles(res.data)).catch(() => {})
    cargarSolicitudesRevision()
  }, [])

  useEffect(() => {
    cargarTrabajos()
  }, [filtroEmpresa])

  async function cargarEmpresas() {
    const res = await getEmpresas()
    setEmpresas(res.data)
  }

  async function cargarTrabajadores() {
    const res = await getUsuarios()
    setUsuarios(res.data)
    setTrabajadores(res.data.filter((u) => u.rol === 'TRABAJADOR'))
  }

  async function cargarSolicitudesRevision() {
    const res = await getSolicitudesMaterial()
    setSolicitudesRevision(res.data.filter((s) => s.estado === 'REVISION'))
    onActualizarPendientes?.()
  }

  async function handleBodega(id) {
    if (!confirm('¿Confirmas que hay stock en bodega? Esto resuelve el retraso de inmediato.')) return
    try {
      await hayEnBodega(id)
      cargarSolicitudesRevision()
      cargarTrabajos()
    } catch (err) {
      alert('Error al confirmar bodega')
    }
  }

  async function handleEnviarCompras(id) {
    try {
      await enviarACompras(id)
      cargarSolicitudesRevision()
      cargarTrabajos()
    } catch (err) {
      alert('Error al enviar a compras')
    }
  }

  async function cargarTrabajos() {
    setCargando(true)
    try {
      const params = filtroEmpresa ? { empresa: filtroEmpresa } : {}
      const res = await getTrabajos(params)
      setTrabajos(res.data)
    } finally {
      setCargando(false)
    }
    onActualizarPendientes?.()
  }

  // Reemplaza un trabajo de la lista con la versión que devolvió la API (ej. al cambiar una etapa).
  function actualizarTrabajoEnLista(actualizado) {
    setTrabajos((prev) => prev.map((x) => (x.id === actualizado.id ? { ...x, ...actualizado } : x)))
  }

  function toggleExpandido(id) {
    const abriendo = !expandido[id]
    setExpandido((prev) => ({ ...prev, [id]: !prev[id] }))

    if (abriendo) {
      const trabajo = trabajos.find((t) => t.id === id)
      const tieneComentariosSinVer =
        trabajo?.comentarios?.some((c) => !c.visto_admin) || trabajo?.bitacora_sin_ver > 0
      if (tieneComentariosSinVer) {
        marcarComentariosVistos(id)
          .then(() => {
            setTrabajos((prev) => prev.map((x) => (x.id === id ? { ...x, bitacora_sin_ver: 0 } : x)))
            onActualizarPendientes?.()
          })
          .catch(() => {})
      }
    }
  }

  async function handleAsignarDesdeBanner(trabajoId) {
    const trabajadorId = trabajadorSeleccionado[trabajoId]
    if (!trabajadorId) {
      alert('Selecciona un trabajador')
      return
    }
    try {
      await actualizarTrabajo(trabajoId, {
        asignado_a: trabajadorId,
        estado: 'EN_PROGRESO',
        aprobado: true,
      })
      setTrabajadorSeleccionado((prev) => ({ ...prev, [trabajoId]: '' }))
      cargarTrabajos()
    } catch (err) {
      alert('Error al asignar trabajador')
    }
  }

  function abrirEdicion(trabajo) {
    setEditando({
      id: trabajo.id,
      descripcion: trabajo.descripcion || '',
      estado: trabajo.estado,
      avance: trabajo.avance,
      tiempo_entrega: trabajo.tiempo_entrega || '',
      asignado_a: trabajo.asignado_a || '',
    })
    setNuevoMaterial({ nombre: '', cantidad: '' })
    setExpandido((prev) => ({ ...prev, [trabajo.id]: true }))
  }

  async function guardarCambios() {
    const descripcion = editando.descripcion.trim()
    if (!descripcion) {
      alert('La descripción no puede quedar vacía')
      return
    }
    const asignandoAhora = Boolean(editando.asignado_a)
    const estadoFinal = asignandoAhora && editando.estado === 'PENDIENTE' ? 'EN_PROGRESO' : editando.estado

    const payload = {
      descripcion,
      estado: estadoFinal,
      avance: editando.avance,
      tiempo_entrega: editando.tiempo_entrega || null,
      asignado_a: editando.asignado_a || null,
    }
    if (asignandoAhora) {
      payload.aprobado = true
    }

    setGuardandoCambios(true)
    try {
      await actualizarTrabajo(editando.id, payload)
      setEditando(null)
      cargarTrabajos()
    } catch (err) {
      alert('Error al actualizar el trabajo')
    } finally {
      setGuardandoCambios(false)
    }
  }

  async function handleCompletar() {
    setCompletando(true)
    try {
      await marcarCompletado(editando.id)
      setEditando(null)
      cargarTrabajos()
    } catch (err) {
      alert('Error al marcar el trabajo como completado')
    } finally {
      setCompletando(false)
    }
  }

  async function handleAprobar(id) {
    setAprobando(id)
    try {
      await aprobarTrabajo(id)
      cargarTrabajos()
    } catch (err) {
      alert('Error al aprobar el trabajo')
    } finally {
      setAprobando(null)
    }
  }

  async function handleEliminar(id, correlativo) {
    if (!confirm(`¿Enviar el trabajo #${correlativo} a la papelera? Podrás restaurarlo desde ahí.`)) return
    setEliminando(id)
    try {
      await eliminarTrabajo(id)
      if (editando?.id === id) setEditando(null)
      cargarTrabajos()
      setVersionPapelera((v) => v + 1)
    } catch (err) {
      alert('Error al eliminar el trabajo')
    } finally {
      setEliminando(null)
    }
  }

  function cerrarNuevoTrabajo() {
    setMostrarNuevoTrabajo(false)
    setEmpresaNuevoTrabajo('')
    setClienteNuevoTrabajo('')
    setCategoriaNuevoTrabajo(null)
  }

  async function handleCrearTrabajoAdmin(formData) {
    try {
      await crearTrabajo(formData)
      cerrarNuevoTrabajo()
      cargarTrabajos()
    } catch (err) {
      alert(err.response?.data?.responsable?.[0] || 'Error al crear el trabajo')
    }
  }

  async function handleSubirFoto(trabajoId, files) {
    if (!files || files.length === 0) return
    setSubiendoFoto(trabajoId)
    try {
      const formData = new FormData()
      const fotos = await prepararArchivos(files) // HEIC y formatos raros -> JPG
      fotos.forEach((f) => formData.append('fotos', f))
      await actualizarFoto(trabajoId, formData)
      cargarTrabajos()
    } catch (err) {
      alert(err.response?.data?.error || 'Error al subir la foto')
    } finally {
      setSubiendoFoto(null)
    }
  }

  async function handleEliminarFoto(trabajoId, fotoId) {
    if (!confirm('¿Seguro que quieres borrar esta foto?')) return
    setSubiendoFoto(trabajoId)
    try {
      await eliminarFotoTrabajo(trabajoId, fotoId)
      cargarTrabajos()
    } catch (err) {
      alert(err.response?.data?.error || 'Error al borrar la foto')
    } finally {
      setSubiendoFoto(null)
    }
  }

  async function handleAgregarMaterialDirecto(trabajoId, data) {
    try {
      await agregarMaterial(trabajoId, data)
      cargarTrabajos()
    } catch (err) {
      alert('Error al agregar el material')
    }
  }

  async function handleAgregarMaterial(trabajoId) {
    if (!nuevoMaterial.nombre || !nuevoMaterial.cantidad) return
    try {
      await agregarMaterial(trabajoId, nuevoMaterial)
      setNuevoMaterial({ nombre: '', cantidad: '' })
      cargarTrabajos()
    } catch (err) {
      alert('Error al agregar el material')
    }
  }

  async function handleEditarMaterial(trabajoId, materialId, datos) {
    try {
      await editarMaterial(trabajoId, materialId, datos)
      cargarTrabajos()
    } catch (err) {
      alert('Error al editar el material')
    }
  }

  async function handleEliminarMaterial(trabajoId, materialId) {
    try {
      await eliminarMaterial(trabajoId, materialId)
      cargarTrabajos()
    } catch (err) {
      alert('Error al eliminar el material')
    }
  }

  function handleComentarioChange(trabajoId, valor) {
    setComentarioTexto((prev) => ({ ...prev, [trabajoId]: valor }))
  }

  async function handleEnviarComentario(trabajoId) {
    const mensaje = (comentarioTexto[trabajoId] || '').trim()
    if (!mensaje) return
    setEnviandoComentario(trabajoId)
    try {
      await agregarComentario(trabajoId, mensaje)
      setComentarioTexto((prev) => ({ ...prev, [trabajoId]: '' }))
      cargarTrabajos()
    } catch (err) {
      alert('Error al enviar el comentario')
    } finally {
      setEnviandoComentario(null)
    }
  }

  if (cargando && trabajos.length === 0) return <p className="text-dark">Cargando...</p>

  const trabajosHistorial = trabajos.filter((t) => t.estado === 'TERMINADO')
  // La carpeta Terminados se muestra de a un mes (según la fecha en que se terminó)
  // para que no se acumulen todos los trabajos en una sola lista.
  const trabajosHistorialDelMes = trabajosHistorial.filter(
    (t) => coincideMes(t.fecha_termino || t.updated_at, mesFiltro)
  )
  const trabajosActivos = trabajos.filter((t) => t.estado !== 'TERMINADO')
  const trabajosSinAsignar = trabajosActivos.filter((t) => t.estado === 'PENDIENTE' && !t.asignado_a)
  const clientesEmpresaNuevoTrabajo = usuarios.filter(
    (u) => u.rol === 'CLIENTE' && String(u.empresa) === String(empresaNuevoTrabajo)
  )

  return (
    <div className="flex flex-col gap-4">
      <div className="bg-white rounded-lg shadow p-4">
        <div className="flex justify-between items-end gap-3">
          <div>
            <label className="block text-sm font-medium mb-1 text-dark">Filtrar por empresa</label>
            <select
              value={filtroEmpresa}
              onChange={(e) => setFiltroEmpresa(e.target.value)}
              className="border rounded p-2 text-sm w-full sm:w-64"
            >
              <option value="">Todas las empresas</option>
              {empresas.map((e) => (
                <option key={e.id} value={e.id}>{e.nombre}</option>
              ))}
            </select>
          </div>
          <button
            type="button"
            onClick={cargarTrabajos}
            className="text-xs text-primary font-medium hover:underline whitespace-nowrap pb-2"
          >
            🔄 Actualizar lista
          </button>
        </div>
      </div>

      <div className="bg-white rounded-lg shadow p-4">
        {!mostrarNuevoTrabajo ? (
          <button
            type="button"
            onClick={() => setMostrarNuevoTrabajo(true)}
            className="bg-primary text-white px-4 py-2 rounded text-sm font-medium hover:bg-primary-light"
          >
            + Nuevo trabajo para un cliente
          </button>
        ) : (
          <div>
            <div className="flex justify-between items-center mb-3">
              <h3 className="text-sm font-bold text-dark">Nuevo trabajo a nombre de un cliente</h3>
              <button type="button" onClick={cerrarNuevoTrabajo} className="text-xs text-gray-500 hover:underline">
                Cancelar
              </button>
            </div>

            <div className="mb-3">
              <label className="block text-sm font-medium mb-1 text-dark">Empresa</label>
              <select
                value={empresaNuevoTrabajo}
                onChange={(e) => {
                  const empresaId = e.target.value
                  setEmpresaNuevoTrabajo(empresaId)
                  setCategoriaNuevoTrabajo(null)
                  const clientes = usuarios.filter(
                    (u) => u.rol === 'CLIENTE' && String(u.empresa) === String(empresaId)
                  )
                  // Si la empresa tiene un solo cliente, se elige solo (no tiene sentido preguntar dos veces).
                  setClienteNuevoTrabajo(clientes.length === 1 ? String(clientes[0].id) : '')
                }}
                className="border rounded p-2 text-sm w-full sm:w-64"
              >
                <option value="">Selecciona una empresa</option>
                {empresas.map((e) => (
                  <option key={e.id} value={e.id}>{e.nombre}</option>
                ))}
              </select>
            </div>

            {empresaNuevoTrabajo && clientesEmpresaNuevoTrabajo.length > 1 && (
              <div className="mb-3">
                <label className="block text-sm font-medium mb-1 text-dark">Cliente</label>
                <select
                  value={clienteNuevoTrabajo}
                  onChange={(e) => {
                    setClienteNuevoTrabajo(e.target.value)
                    setCategoriaNuevoTrabajo(null)
                  }}
                  className="border rounded p-2 text-sm w-full sm:w-64"
                >
                  <option value="">Selecciona un cliente</option>
                  {clientesEmpresaNuevoTrabajo.map((c) => (
                    <option key={c.id} value={c.id}>
                      {[c.first_name, c.last_name].filter(Boolean).join(' ') || c.username}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {empresaNuevoTrabajo && clientesEmpresaNuevoTrabajo.length === 1 && (
              <p className="text-xs text-gray-500 mb-3">
                Cliente: {[clientesEmpresaNuevoTrabajo[0].first_name, clientesEmpresaNuevoTrabajo[0].last_name].filter(Boolean).join(' ') || clientesEmpresaNuevoTrabajo[0].username}
              </p>
            )}

            {empresaNuevoTrabajo && clientesEmpresaNuevoTrabajo.length === 0 && (
              <p className="text-xs text-gray-500 mb-3">
                Esta empresa todavía no tiene un usuario cliente creado — créalo primero en Empresas/Usuarios.
              </p>
            )}

            {clienteNuevoTrabajo && !categoriaNuevoTrabajo && (
              <div className="mb-1">
                <label className="block text-sm font-medium mb-2 text-dark">¿Qué tipo de trabajo?</label>
                <div className="flex flex-wrap gap-2">
                  {CATEGORIAS_FORMULARIO.map((cat) => (
                    <button
                      key={cat.valor}
                      type="button"
                      onClick={() => setCategoriaNuevoTrabajo(cat)}
                      className="border rounded px-3 py-2 text-sm hover:bg-primary/5 hover:border-primary"
                    >
                      {cat.etiqueta}
                    </button>
                  ))}
                </div>
                <p className="text-xs text-gray-500 mt-2">
                  Ferretería e insumos se piden desde el catálogo, conectado como el cliente — no desde aquí.
                </p>
              </div>
            )}

            {categoriaNuevoTrabajo && (
              <FormularioTrabajo
                categoria={categoriaNuevoTrabajo.valor}
                categoriaLabel={categoriaNuevoTrabajo.etiqueta}
                empresaId={empresaNuevoTrabajo}
                clienteId={clienteNuevoTrabajo}
                onGuardar={handleCrearTrabajoAdmin}
                onCancelar={() => setCategoriaNuevoTrabajo(null)}
              />
            )}
          </div>
        )}
      </div>

      {/* Carpeta Terminados: justo después del filtro por empresa */}
      {trabajosHistorial.length > 0 && (
        <div className="bg-white rounded-lg shadow p-4">
          <button
            onClick={() => setMostrarHistorial(!mostrarHistorial)}
            className="text-primary text-sm font-medium hover:underline"
          >
            {mostrarHistorial ? '▲ Ocultar' : '▼ Ver'} carpeta Terminados ({trabajosHistorial.length})
          </button>

          {mostrarHistorial && (
            <div className="flex flex-col gap-3 mt-3">
              <div className="flex flex-wrap items-center gap-2 bg-gray-50 rounded-lg p-3">
                <label className="text-xs font-medium text-dark whitespace-nowrap">Mes:</label>
                <select
                  value={mesFiltro.split('-')[1]}
                  onChange={(e) => setMesFiltro(`${mesFiltro.split('-')[0]}-${e.target.value}`)}
                  className="border rounded p-1.5 text-sm bg-white"
                >
                  <option value={TODOS_LOS_MESES}>Todos los meses</option>
                  {MESES.map((nombre, idx) => (
                    <option key={idx} value={String(idx + 1).padStart(2, '0')}>{nombre}</option>
                  ))}
                </select>
                <select
                  value={mesFiltro.split('-')[0]}
                  onChange={(e) => setMesFiltro(`${e.target.value}-${mesFiltro.split('-')[1]}`)}
                  className="border rounded p-1.5 text-sm bg-white"
                >
                  {anosDisponibles().map((anio) => (
                    <option key={anio} value={anio}>{anio}</option>
                  ))}
                </select>
                <span className="text-xs text-gray-500">
                  {trabajosHistorialDelMes.length} trabajo(s) terminado(s) en {nombreMes(mesFiltro)}
                </span>
              </div>

              {trabajosHistorialDelMes.length === 0 && (
                <div className="bg-gray-50 rounded-lg p-6 text-center text-gray-500 text-sm">
                  No hay trabajos terminados en {nombreMes(mesFiltro)}.
                </div>
              )}

              {trabajosHistorialDelMes.map((t) => {
                const estaExpandido = Boolean(expandido[t.id])
                return (
                  <div key={t.id} className={`rounded-lg shadow p-4 ${claseTarjetaCotizacion(t)}`}>
                    <button
                      type="button"
                      onClick={() => toggleExpandido(t.id)}
                      className="w-full flex justify-between items-start text-left gap-3"
                    >
                      <div className="flex gap-3 min-w-0">
                        <span className="text-xs font-bold text-primary bg-primary/10 rounded px-1.5 py-0.5 h-fit shrink-0">
                          #{t.correlativo}
                        </span>
                        <div className="min-w-0">
                          <p className="text-sm font-bold text-dark uppercase">{t.categoria_display}</p>
                          <p className="text-sm text-gray-600">{t.empresa_nombre || t.cliente_nombre}</p>
                          <p className="text-sm text-gray-700 mt-1 truncate">{t.descripcion}</p>
                          <FechasTrabajo trabajo={t} />
                        </div>
                      </div>
                      <div className="flex flex-col items-end gap-1 shrink-0">
                        <BadgeEstado estado={t.estado} />
                        <EtiquetaCotizacion trabajo={t} />
                        {t.folio_cotizacion && (
                          <span className="text-xs font-bold text-primary whitespace-nowrap">Folio {t.folio_cotizacion}</span>
                        )}
                        <span className="text-xs text-gray-400">{estaExpandido ? '▲' : '▼'}</span>
                      </div>
                    </button>

                    {estaExpandido && (
                      <div className="mt-3 pt-3 border-t">
                        <p className="text-sm font-medium text-dark mb-1">{t.cliente_nombre}</p>
                        <DescripcionEditable trabajo={t} onGuardado={cargarTrabajos} />

                        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-gray-500 mb-3">
                          <span>Centro de costo: {t.centro_costo}</span>
                          {t.responsable_nombre && <span>Responsable: {t.responsable_nombre}</span>}
                          {t.asignado_a_nombre && <span>Realizado por: {t.asignado_a_nombre}</span>}
                          <span>
                            {t.modalidad_entrega
                              ? (t.modalidad_entrega === 'RETIRO' ? '✅ Retiro en local' : `✅ Despacho a ${t.direccion_entrega}`)
                              : '⏳ Cliente aún no elige retiro/despacho'}
                          </span>
                        </div>

                        <GaleriaFotosAdmin
                          trabajo={t}
                          subiendo={subiendoFoto}
                          onSubir={handleSubirFoto}
                          onEliminar={handleEliminarFoto}
                          onVerFoto={setFotoAmpliada}
                        />

                        <ProyectoFabricacion
                          trabajo={t}
                          esAdmin
                          usuarioId={usuario?.id}
                          onTrabajoActualizado={actualizarTrabajoEnLista}
                        />

                        <FichaFlexibleAdmin trabajo={t} productos={productosFlexibles} onGuardado={cargarTrabajos} />

                        <ListaMateriales
                          trabajoId={t.id}
                          materiales={t.materiales}
                          onEditar={handleEditarMaterial}
                          onEliminar={handleEliminarMaterial}
                        />

                        <FormularioMaterialAdmin trabajoId={t.id} onAgregar={handleAgregarMaterialDirecto} />

                        <button
                          onClick={() => setCotizando(t)}
                          className="mb-3 text-primary text-sm font-medium hover:underline"
                        >
                          💰 Generar cotización
                        </button>

                        <div className="border-t pt-3">
                          <p className="text-xs font-bold text-dark mb-2">Comentarios</p>
                          {t.comentarios?.length > 0 ? (
                            <div className="flex flex-col gap-2 max-h-48 overflow-y-auto">
                              {t.comentarios.map((c) => (
                                <div key={c.id} className="bg-gray-50 rounded p-2 text-sm">
                                  <p className="text-xs font-medium text-dark">
                                    {c.autor_nombre}
                                    {c.responsable_nombre && (
                                      <span className="text-gray-400 font-normal"> — encargado: {c.responsable_nombre}</span>
                                    )}{' '}
                                    <span className="text-gray-400 font-normal">
                                      ({c.autor_rol === 'ADMIN' ? 'Admin' : 'Cliente'})
                                    </span>
                                  </p>
                                  <p className="text-gray-700">{c.mensaje}</p>
                                </div>
                              ))}
                            </div>
                          ) : (
                            <p className="text-xs text-gray-400">Todavía no hay comentarios.</p>
                          )}
                        </div>

                        <div className="border-t pt-3 mt-3">
                          <button
                            onClick={() => handleEliminar(t.id, t.correlativo)}
                            disabled={eliminando === t.id}
                            className="text-danger text-xs font-medium hover:underline disabled:opacity-50"
                          >
                            {eliminando === t.id ? 'Eliminando...' : '🗑 Eliminar trabajo'}
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </div>
      )}

      {/* Trabajos pendientes sin trabajador asignado */}
      {trabajosSinAsignar.length > 0 && (
        <div className="bg-white rounded-lg shadow border-l-4 border-primary p-4">
          <button
            type="button"
            onClick={() => setMostrarSinAsignar(!mostrarSinAsignar)}
            className="w-full flex justify-between items-center text-left"
          >
            <h3 className="text-sm font-bold text-primary">
              🧑‍🔧 {trabajosSinAsignar.length} trabajo(s) pendiente(s) sin asignar
            </h3>
            <span className="text-xs text-primary">{mostrarSinAsignar ? '▲' : '▼'}</span>
          </button>

          {mostrarSinAsignar && (
            <div className="flex flex-col gap-3 mt-3">
              {trabajosSinAsignar.map((t) => (
                <div key={t.id} className="bg-primary/5 rounded p-3">
                  <p className="text-xs font-bold text-primary uppercase">{t.categoria_display} #{t.correlativo}</p>
                  <p className="text-xs text-gray-600 mt-0.5">{t.empresa_nombre || t.cliente_nombre}</p>
                  <p className="text-sm text-gray-700 mt-1">{t.descripcion}</p>
                  <div className="flex gap-2 mt-2">
                    <select
                      value={trabajadorSeleccionado[t.id] || ''}
                      onChange={(e) =>
                        setTrabajadorSeleccionado((prev) => ({ ...prev, [t.id]: e.target.value }))
                      }
                      className="flex-1 border rounded p-1.5 text-sm"
                    >
                      <option value="">Elige trabajador</option>
                      {trabajadores.map((tr) => (
                        <option key={tr.id} value={tr.id}>{tr.username}</option>
                      ))}
                    </select>
                    <button
                      onClick={() => handleAsignarDesdeBanner(t.id)}
                      className="bg-primary text-white px-3 py-1.5 rounded text-sm font-medium hover:bg-primary-light whitespace-nowrap"
                    >
                      Asignar
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Notificaciones de retraso por revisar */}
      {solicitudesRevision.length > 0 && (
        <div className="bg-white rounded-lg shadow border-l-4 border-danger p-4">
          <h3 className="text-sm font-bold text-danger mb-3">
            🧰 {solicitudesRevision.length} solicitud(es) de material/herramienta por revisar
          </h3>
          <div className="flex flex-col gap-3">
            {solicitudesRevision.map((s) => (
              <div key={s.id} className="bg-danger/5 rounded p-3">
                {s.trabajo ? (
                  <>
                    <p className="text-xs font-bold text-primary uppercase">
                      {s.trabajo_categoria} #{s.trabajo_correlativo}
                    </p>
                    <p className="text-sm font-medium text-dark">{s.empresa_nombre || s.cliente_nombre}</p>
                    <p className="text-sm text-gray-600 mt-1">{s.trabajo_descripcion}</p>
                  </>
                ) : (
                  <>
                    <p className="text-xs font-bold text-primary uppercase">Pedido suelto (sin trabajo asociado)</p>
                    <p className="text-sm font-medium text-dark">{s.solicitante_nombre || 'Trabajador'}</p>
                  </>
                )}
                <p className="text-xs text-gray-400 mt-1">
                  {new Date(s.created_at).toLocaleString('es-CL', { dateStyle: 'short', timeStyle: 'short' })}
                </p>
                {s.descripcion && <p className="text-sm text-danger mt-2 font-medium">Solicita: {s.descripcion}</p>}
                <div className="flex gap-2 mt-3">
                  <button
                    onClick={() => handleBodega(s.id)}
                    className="flex-1 bg-primary text-white px-3 py-2 rounded text-sm font-medium hover:bg-primary-light"
                  >
                    📦 Hay en bodega
                  </button>
                  <button
                    onClick={() => handleEnviarCompras(s.id)}
                    className="flex-1 bg-dark text-white px-3 py-2 rounded text-sm font-medium hover:bg-dark-soft"
                  >
                    🛒 Enviar a compras
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {trabajosActivos.length === 0 && (
        <div className="bg-white rounded-lg shadow p-8 text-center text-gray-500">
          No hay trabajos de maestranza todavía.
        </div>
      )}

      {trabajosActivos.map((t) => {
        const estaEnEdicion = editando?.id === t.id
        const avanceEnEdicion = estaEnEdicion ? Number(editando.avance) : Number(t.avance)
        const listoParaCompletar = estaEnEdicion && avanceEnEdicion >= 100 && editando.estado !== 'TERMINADO'
        const estaExpandido = Boolean(expandido[t.id])

        return (
          <div key={t.id} className="bg-white rounded-lg shadow p-4">
            <button
              type="button"
              onClick={() => toggleExpandido(t.id)}
              className="w-full flex justify-between items-start text-left gap-3"
            >
              <div className="flex gap-3 min-w-0 items-center">
                <span className="text-xs font-bold text-primary bg-primary/10 rounded px-1.5 py-0.5 h-fit shrink-0">
                  #{t.correlativo}
                </span>
                <div className="min-w-0">
                  <p className="text-sm font-bold text-dark uppercase">{t.categoria_display}</p>
                  <p className="text-xs text-gray-500 truncate">{t.empresa_nombre || t.cliente_nombre}</p>
                  {etapaActual(t) && (
                    <p className="text-xs text-primary truncate">
                      Etapa: {etapaActual(t).nombre} · {t.avance}%
                    </p>
                  )}
                </div>
              </div>
              <div className="flex flex-col items-end gap-1 shrink-0">
                <BadgeEstado estado={t.estado} />
                {t.bitacora_sin_ver > 0 && (
                  <span className="text-[10px] font-bold bg-danger text-white rounded-full px-2 py-0.5 whitespace-nowrap">
                    {t.bitacora_sin_ver} nueva(s) en bitácora
                  </span>
                )}
                <span className="text-xs text-gray-400">{estaExpandido ? '▲' : '▼'}</span>
              </div>
            </button>

            {estaExpandido && (
              <div className="mt-3 pt-3 border-t">
                <div className="flex justify-between items-start mb-2">
                  <div>
                    <p className="text-sm text-gray-600">{t.descripcion}</p>
                    <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-gray-500 mt-1">
                      <span>Avance: {t.avance}%</span>
                      {t.tiempo_entrega && <span>Entrega: {t.tiempo_entrega}</span>}
                    </div>
                    <FechasTrabajo trabajo={t} />
                    {t.estado === 'PENDIENTE' && !t.asignado_a && (
                      <p className="text-xs text-primary font-medium mt-1">🧑‍🔧 Sin trabajador asignado</p>
                    )}
                  </div>
                  {t.aprobado ? (
                    <span className="text-xs text-green-700 bg-green-100 px-2 py-0.5 rounded whitespace-nowrap">Aprobado</span>
                  ) : (
                    <button
                      onClick={() => handleAprobar(t.id)}
                      disabled={aprobando === t.id}
                      className="text-xs text-white bg-primary px-2 py-0.5 rounded hover:bg-primary-light whitespace-nowrap disabled:opacity-60 flex items-center gap-1.5"
                    >
                      {aprobando === t.id && <Spinner className="h-3 w-3" />}
                      {aprobando === t.id ? 'Aprobando...' : 'Aprobar trabajo'}
                    </button>
                  )}
                </div>

                <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-gray-500 mb-3">
                  <span>Centro de costo: {t.centro_costo}</span>
                  {t.responsable_nombre && <span>Responsable: {t.responsable_nombre}</span>}
                  {t.asignado_a_nombre && <span>Asignado a: {t.asignado_a_nombre}</span>}
                  {t.modalidad_entrega && (
                    <span>{t.modalidad_entrega === 'RETIRO' ? 'Retiro en local' : 'DESPACHO'}</span>
                  )}
                </div>

                <GaleriaFotosAdmin
                  trabajo={t}
                  subiendo={subiendoFoto}
                  onSubir={handleSubirFoto}
                  onEliminar={handleEliminarFoto}
                  onVerFoto={setFotoAmpliada}
                />

                <ProyectoFabricacion
                  trabajo={t}
                  esAdmin
                  usuarioId={usuario?.id}
                  onTrabajoActualizado={actualizarTrabajoEnLista}
                />

                <FichaFlexibleAdmin trabajo={t} productos={productosFlexibles} onGuardado={cargarTrabajos} />

                <ListaMateriales
                  trabajoId={t.id}
                  materiales={t.materiales}
                  onEditar={handleEditarMaterial}
                  onEliminar={handleEliminarMaterial}
                />

                {t.retrasado && (
                  <div className="mb-3 bg-danger/10 border border-danger/30 rounded p-3">
                    <p className="text-sm font-bold text-danger">⚠️ Trabajo en espera de material</p>
                    {t.motivo_retraso && <p className="text-xs text-danger mt-1">{t.motivo_retraso}</p>}
                    <p className="text-xs text-gray-500 mt-1">Revisa el aviso arriba, o en la pestaña "Compras" si ya se envió a comprar.</p>
                  </div>
                )}

                {t.aprobado && (!esProyectoFabricacion(t) || t.comentarios?.length > 0) && (
                  <div className="mb-3 border-t pt-3">
                    <div className="flex justify-between items-center mb-2">
                      <p className="text-xs font-bold text-dark">
                        {esProyectoFabricacion(t) ? 'Comentarios anteriores' : 'Comentarios'}
                      </p>
                      <button onClick={cargarTrabajos} className="text-xs text-primary hover:underline">
                        🔄 Actualizar
                      </button>
                    </div>

                    {t.comentarios?.length > 0 ? (
                      <div className="flex flex-col gap-2 mb-2 max-h-48 overflow-y-auto">
                        {t.comentarios.map((c) => (
                          <div key={c.id} className="bg-gray-50 rounded p-2 text-sm">
                            <p className="text-xs font-medium text-dark">
                              {c.autor_nombre}
                              {c.responsable_nombre && (
                                <span className="text-gray-400 font-normal"> — encargado: {c.responsable_nombre}</span>
                              )}{' '}
                              <span className="text-gray-400 font-normal">
                                ({c.autor_rol === 'ADMIN' ? 'Admin' : 'Cliente'})
                              </span>
                            </p>
                            <p className="text-gray-700">{c.mensaje}</p>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <p className="text-xs text-gray-400 mb-2">Todavía no hay comentarios.</p>
                    )}

                    {!esProyectoFabricacion(t) && <div className="flex gap-2">
                      <input
                        value={comentarioTexto[t.id] || ''}
                        onChange={(e) => handleComentarioChange(t.id, e.target.value)}
                        onKeyDown={(e) => e.key === 'Enter' && handleEnviarComentario(t.id)}
                        placeholder="Responde al cliente..."
                        className="flex-1 border rounded p-2 text-sm"
                      />
                      <button
                        onClick={() => handleEnviarComentario(t.id)}
                        disabled={enviandoComentario === t.id}
                        className="bg-primary text-white px-3 py-2 rounded text-sm font-medium hover:bg-primary-light disabled:opacity-50"
                      >
                        Enviar
                      </button>
                    </div>}
                  </div>
                )}

                {estaEnEdicion ? (
                  <div className="border-t pt-3 mt-2 flex flex-col gap-3 bg-gray-50 -mx-4 -mb-4 p-4 rounded-b-lg">
                    <div>
                      <label className="block text-xs font-medium mb-1 text-dark">Descripción del trabajo</label>
                      <textarea
                        value={editando.descripcion}
                        onChange={(e) => setEditando({ ...editando, descripcion: e.target.value })}
                        rows={3}
                        className="w-full border rounded p-2 text-sm"
                      />
                    </div>
                    <div className="grid grid-cols-2 gap-3">
                      <div>
                        <label className="block text-xs font-medium mb-1 text-dark">Estado</label>
                        <select
                          value={editando.estado}
                          onChange={(e) => setEditando({ ...editando, estado: e.target.value })}
                          className="w-full border rounded p-2 text-sm"
                        >
                          <option value="PENDIENTE">Pendiente</option>
                          <option value="EN_PROGRESO">En progreso</option>
                        </select>
                        <p className="text-xs text-gray-400 mt-1">
                          Para marcarlo como Terminado, sube el avance a 100% y usa el botón de abajo.
                        </p>
                      </div>
                      <div>
                        <label className="block text-xs font-medium mb-1 text-dark">Avance (%)</label>
                        <input
                          type="number" min="0" max="100" value={editando.avance}
                          onChange={(e) => setEditando({ ...editando, avance: e.target.value })}
                          className="w-full border rounded p-2 text-sm"
                        />
                        {t.etapas?.length > 0 ? (
                          <p className="text-xs text-gray-400 mt-1">Este proyecto tiene etapas: el avance se recalcula al cambiarlas.</p>
                        ) : t.estado === 'PENDIENTE' && (
                          <p className="text-xs text-gray-400 mt-1">Al pasar a En progreso (o asignar un trabajador) parte en 25%.</p>
                        )}
                      </div>
                      <div>
                        <label className="block text-xs font-medium mb-1 text-dark">Tiempo de entrega</label>
                        <input
                          type="date" value={editando.tiempo_entrega}
                          onChange={(e) => setEditando({ ...editando, tiempo_entrega: e.target.value })}
                          className="w-full border rounded p-2 text-sm"
                        />
                      </div>
                      <div>
                        <label className="block text-xs font-medium mb-1 text-dark">Trabajador asignado</label>
                        <select
                          value={editando.asignado_a}
                          onChange={(e) => setEditando({ ...editando, asignado_a: e.target.value })}
                          className="w-full border rounded p-2 text-sm"
                        >
                          <option value="">Sin asignar</option>
                          {trabajadores.map((tr) => (
                            <option key={tr.id} value={tr.id}>{tr.username}</option>
                          ))}
                        </select>
                      </div>
                    </div>

                    {listoParaCompletar && (
                      <div className="border-t pt-3 bg-primary/5 -mx-4 px-4 py-3">
                        <p className="text-sm font-medium text-dark mb-2">
                          Avance al 100% — marca el trabajo como completado:
                        </p>
                        <button
                          onClick={handleCompletar}
                          disabled={completando}
                          className="w-full bg-primary text-white px-3 py-2 rounded text-sm font-medium hover:bg-primary-light disabled:opacity-60 flex items-center justify-center gap-2"
                        >
                          {completando && <Spinner />}
                          {completando ? 'Marcando como completado...' : 'Marcar trabajo como completado'}
                        </button>
                      </div>
                    )}

                    <div className="border-t pt-3">
                      <label className="block text-xs font-medium mb-1 text-dark">Agregar material usado</label>
                      <div className="grid grid-cols-2 gap-2">
                        <input
                          placeholder="Nombre"
                          value={nuevoMaterial.nombre}
                          onChange={(e) => setNuevoMaterial({ ...nuevoMaterial, nombre: e.target.value })}
                          className="border rounded p-2 text-sm"
                        />
                        <input
                          placeholder="Cantidad (ej: 5 m, 2 kg, 3 planchas)"
                          value={nuevoMaterial.cantidad}
                          onChange={(e) => setNuevoMaterial({ ...nuevoMaterial, cantidad: e.target.value })}
                          className="border rounded p-2 text-sm"
                        />
                      </div>
                      <button
                        type="button"
                        onClick={() => handleAgregarMaterial(t.id)}
                        className="mt-2 text-xs bg-dark text-white px-3 py-1.5 rounded hover:bg-dark-soft"
                      >
                        + Agregar material
                      </button>
                    </div>

                    <div className="flex gap-2 justify-between items-center">
                      <div className="flex gap-2">
                        <button
                          onClick={guardarCambios}
                          disabled={guardandoCambios}
                          className="bg-primary text-white px-4 py-2 rounded hover:bg-primary-light text-sm font-medium disabled:opacity-60 flex items-center gap-2"
                        >
                          {guardandoCambios && <Spinner />}
                          {guardandoCambios ? 'Guardando...' : 'Guardar cambios'}
                        </button>
                        <button onClick={() => setEditando(null)} disabled={guardandoCambios} className="bg-dark/10 text-dark px-4 py-2 rounded hover:bg-dark/20 text-sm disabled:opacity-60">
                          Cerrar
                        </button>
                      </div>
                      <button
                        onClick={() => handleEliminar(t.id, t.correlativo)}
                        disabled={eliminando === t.id}
                        className="text-danger text-xs font-medium hover:underline disabled:opacity-50"
                      >
                        {eliminando === t.id ? 'Eliminando...' : '🗑 Eliminar trabajo'}
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="flex justify-between items-center">
                    <button onClick={() => abrirEdicion(t)} className="text-primary text-sm font-medium hover:underline">
                      Actualizar / asignar / materiales
                    </button>
                    <button
                      onClick={() => handleEliminar(t.id, t.correlativo)}
                      disabled={eliminando === t.id}
                      className="text-danger text-xs font-medium hover:underline disabled:opacity-50"
                    >
                      {eliminando === t.id ? 'Eliminando...' : '🗑 Eliminar'}
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>
        )
      })}

      {cotizando && (
        <CotizacionModal
          trabajo={cotizando}
          onCerrar={() => {
            setCotizando(null)
            // La cotización recién generada queda bloqueada: se recarga para ver el trabajo en verde.
            cargarTrabajos()
          }}
        />
      )}

      <PapeleraTrabajos version={versionPapelera} onRestaurado={cargarTrabajos} />

      <VisorFoto src={fotoAmpliada} onClose={() => setFotoAmpliada(null)} />
    </div>
  )
}