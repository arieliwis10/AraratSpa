import { useEffect } from 'react'
import { driveMiniatura, driveVistaPrevia, driveVer } from '../../api/proyectos'

// Visor a pantalla completa de los archivos de la bitácora (guardados en
// Google Drive). Fotos como imagen; videos y documentos con el reproductor de
// Drive. Se navega con las flechas (pantalla o teclado) y se cierra con Esc.
export default function VisorArchivoDrive({ archivos, indice, onCambiar, onClose }) {
  const archivo = indice != null ? archivos[indice] : null
  const hayAnterior = indice > 0
  const haySiguiente = indice != null && indice < archivos.length - 1

  useEffect(() => {
    if (!archivo) return
    function onTecla(e) {
      if (e.key === 'Escape') onClose()
      if (e.key === 'ArrowLeft' && hayAnterior) onCambiar(indice - 1)
      if (e.key === 'ArrowRight' && haySiguiente) onCambiar(indice + 1)
    }
    window.addEventListener('keydown', onTecla)
    return () => window.removeEventListener('keydown', onTecla)
  }, [archivo, indice, hayAnterior, haySiguiente, onCambiar, onClose])

  if (!archivo) return null

  const flecha =
    'absolute top-1/2 -translate-y-1/2 z-10 w-11 h-11 rounded-full bg-white/15 hover:bg-white/30 text-white text-2xl flex items-center justify-center'

  return (
    <div className="fixed inset-0 bg-black/90 z-50 flex flex-col" onClick={onClose}>
      <div
        className="flex items-center justify-between gap-3 px-4 py-3 text-white"
        onClick={(e) => e.stopPropagation()}
      >
        <p className="text-sm truncate">
          {archivo.nombre}
          {archivos.length > 1 && (
            <span className="text-white/50"> · {indice + 1} de {archivos.length}</span>
          )}
        </p>
        <div className="flex items-center gap-2 shrink-0">
          <a
            href={driveVer(archivo.drive_id)}
            target="_blank"
            rel="noreferrer"
            className="text-xs font-medium bg-white/15 hover:bg-white/30 rounded px-3 py-1.5"
          >
            Abrir en Drive ↗
          </a>
          <button
            type="button"
            onClick={onClose}
            className="text-3xl leading-none w-10 h-10 flex items-center justify-center"
            aria-label="Cerrar"
          >
            ×
          </button>
        </div>
      </div>

      <div className="relative flex-1 flex items-center justify-center px-2 pb-4 min-h-0">
        {hayAnterior && (
          <button
            type="button"
            className={`${flecha} left-2`}
            onClick={(e) => { e.stopPropagation(); onCambiar(indice - 1) }}
            aria-label="Anterior"
          >
            ‹
          </button>
        )}

        {archivo.tipo === 'IMAGEN' ? (
          <img
            key={archivo.drive_id}
            src={driveMiniatura(archivo.drive_id, 2000)}
            alt={archivo.nombre}
            className="max-w-full max-h-full object-contain rounded"
            onClick={(e) => e.stopPropagation()}
          />
        ) : (
          <iframe
            key={archivo.drive_id}
            src={driveVistaPrevia(archivo.drive_id)}
            title={archivo.nombre}
            allow="autoplay; fullscreen"
            allowFullScreen
            className="w-full max-w-4xl h-full max-h-[80vh] rounded bg-black"
            onClick={(e) => e.stopPropagation()}
          />
        )}

        {haySiguiente && (
          <button
            type="button"
            className={`${flecha} right-2`}
            onClick={(e) => { e.stopPropagation(); onCambiar(indice + 1) }}
            aria-label="Siguiente"
          >
            ›
          </button>
        )}
      </div>
    </div>
  )
}
