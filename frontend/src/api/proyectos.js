import api from './axios'

// Proyectos de Fabricación: bitácora (archivos en Google Drive) y etapas.

export const getBitacora = (trabajoId) => api.get(`trabajos-maestranza/${trabajoId}/bitacora/`)

// datos: { texto, archivos: [driveId], etapa, interna (admin), responsable (cliente) }
export const crearEntradaBitacora = (trabajoId, datos) =>
  api.post(`trabajos-maestranza/${trabajoId}/bitacora/`, datos)

export const eliminarEntradaBitacora = (trabajoId, entradaId) =>
  api.delete(`trabajos-maestranza/${trabajoId}/bitacora/${entradaId}/`)

export const crearEtapas = (trabajoId, nombres) =>
  api.post(`trabajos-maestranza/${trabajoId}/etapas/`, { nombres })

// datos: { nombre } | { estado } | { mover: 'arriba' | 'abajo' }
export const actualizarEtapa = (trabajoId, etapaId, datos) =>
  api.patch(`trabajos-maestranza/${trabajoId}/etapas/${etapaId}/`, datos)

export const eliminarEtapa = (trabajoId, etapaId) =>
  api.delete(`trabajos-maestranza/${trabajoId}/etapas/${etapaId}/`)

/**
 * Sube un archivo a la carpeta de Drive del proyecto, directo desde el
 * navegador (no pasa por nuestro servidor). Devuelve el id del archivo en Drive.
 * onProgreso recibe un número entre 0 y 1.
 */
export async function subirArchivoADrive(trabajoId, archivo, onProgreso) {
  const { data } = await api.post(`trabajos-maestranza/${trabajoId}/drive_subida/`, {
    nombre: archivo.name,
    mime_type: archivo.type,
    tamano: archivo.size,
  })

  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('PUT', data.upload_url)
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgreso?.(e.loaded / e.total)
    }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText).id)
        } catch {
          reject(new Error('Respuesta inesperada de Google Drive'))
        }
      } else {
        reject(new Error(`Google Drive rechazó la subida (${xhr.status})`))
      }
    }
    xhr.onerror = () => reject(new Error('Se cortó la conexión mientras se subía el archivo'))
    xhr.send(archivo)
  })
}

// URLs para mostrar los archivos de Drive (están compartidos "con el enlace").
export const driveMiniatura = (id, ancho = 400) => `https://drive.google.com/thumbnail?id=${id}&sz=w${ancho}`
export const driveVistaPrevia = (id) => `https://drive.google.com/file/d/${id}/preview`
export const driveVer = (id) => `https://drive.google.com/file/d/${id}/view`
