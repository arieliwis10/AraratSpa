import { useState } from 'react'
import { driveMiniatura } from '../../api/proyectos'

const ICONOS = { IMAGEN: '🖼️', VIDEO: '🎬', ARCHIVO: '📄' }

// Miniatura de un archivo de Drive. Si Drive todavía no generó la vista
// previa (pasa con los videos recién subidos) o es un documento, muestra un
// ícono con el nombre.
export default function MiniaturaDrive({ archivo, onClick, className = 'w-24 h-24' }) {
  const [fallo, setFallo] = useState(false)
  const conImagen = archivo.tipo !== 'ARCHIVO' && !fallo

  return (
    <button
      type="button"
      onClick={onClick}
      title={archivo.nombre}
      className={`relative shrink-0 rounded-lg overflow-hidden border bg-gray-100 hover:opacity-90 ${className}`}
    >
      {conImagen ? (
        <img
          src={driveMiniatura(archivo.drive_id)}
          alt={archivo.nombre}
          loading="lazy"
          referrerPolicy="no-referrer"
          onError={() => setFallo(true)}
          className="w-full h-full object-cover"
        />
      ) : (
        <span className="w-full h-full flex flex-col items-center justify-center gap-1 p-1">
          <span className="text-2xl">{ICONOS[archivo.tipo]}</span>
          <span className="text-[10px] leading-tight text-gray-600 line-clamp-2 break-all">{archivo.nombre}</span>
        </span>
      )}
      {archivo.tipo === 'VIDEO' && conImagen && (
        <span className="absolute inset-0 flex items-center justify-center bg-black/25">
          <span className="w-8 h-8 rounded-full bg-white/90 text-dark text-sm flex items-center justify-center pl-0.5">▶</span>
        </span>
      )}
    </button>
  )
}
