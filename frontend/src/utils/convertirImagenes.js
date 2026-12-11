// Convierte a JPG las imágenes en formatos que el navegador o Google Drive no
// muestran bien (HEIC/HEIF de iPhone, BMP, TIFF, AVIF...) antes de subirlas.
// JPG, PNG, GIF y WebP se suben tal cual; videos y documentos no se tocan.

// Para los <input type="file">: en Windows "image/*" a veces no muestra los .heic.
export const ACEPTA_IMAGENES = 'image/*,.heic,.heif'

const FORMATOS_WEB = ['image/jpeg', 'image/png', 'image/gif', 'image/webp']
const EXT_HEIC = /\.(heic|heif)$/i
const EXT_RARAS = /\.(heic|heif|bmp|tif|tiff|avif)$/i
const CALIDAD_JPG = 0.9

function esHeic(file) {
  return /^image\/hei[cf](-sequence)?$/i.test(file.type) || EXT_HEIC.test(file.name)
}

function esImagenRara(file) {
  if (esHeic(file)) return true
  if (file.type) return file.type.startsWith('image/') && !FORMATOS_WEB.includes(file.type.toLowerCase())
  // Sin tipo (pasa en Windows con formatos que no conoce): se mira la extensión.
  return EXT_RARAS.test(file.name)
}

function nombreJpg(nombre) {
  const base = nombre.replace(/\.[^./\\]+$/, '')
  return `${base || 'imagen'}.jpg`
}

// Dibuja la imagen en un canvas (fondo blanco, por si tenía transparencia) y la exporta a JPG.
async function aJpgConCanvas(fuente) {
  const bitmap = await createImageBitmap(fuente)
  try {
    const canvas = document.createElement('canvas')
    canvas.width = bitmap.width
    canvas.height = bitmap.height
    const ctx = canvas.getContext('2d')
    ctx.fillStyle = '#fff'
    ctx.fillRect(0, 0, canvas.width, canvas.height)
    ctx.drawImage(bitmap, 0, 0)
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', CALIDAD_JPG))
    if (!blob) throw new Error('No se pudo generar el JPG')
    return blob
  } finally {
    bitmap.close?.()
  }
}

async function aJpgDesdeHeic(file) {
  try {
    // Se carga solo cuando alguien sube un HEIC (la librería es pesada).
    const { heicTo } = await import('heic-to')
    return await heicTo({ blob: file, type: 'image/jpeg', quality: CALIDAD_JPG })
  } catch (err) {
    // Safari sabe leer HEIC por sí solo: segundo intento con el navegador.
    try {
      return await aJpgConCanvas(file)
    } catch {
      throw err
    }
  }
}

/**
 * Devuelve el archivo listo para subir: si es una imagen en formato raro, una
 * copia en JPG; si no, el mismo archivo. Si no se puede convertir, devuelve el
 * original para no perder la subida.
 */
export async function aJpgSiHaceFalta(file) {
  if (!file || !esImagenRara(file)) return file
  try {
    const blob = esHeic(file) ? await aJpgDesdeHeic(file) : await aJpgConCanvas(file)
    return new File([blob], nombreJpg(file.name), { type: 'image/jpeg', lastModified: file.lastModified })
  } catch (err) {
    console.warn(`No se pudo convertir "${file.name}" a JPG; se sube el original.`, err)
    return file
  }
}

/** Igual que aJpgSiHaceFalta, para una lista de archivos (FileList o array). */
export function prepararArchivos(files) {
  return Promise.all(Array.from(files || []).map(aJpgSiHaceFalta))
}
