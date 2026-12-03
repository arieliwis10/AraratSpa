export const esProyectoFabricacion = (trabajo) => trabajo?.categoria === 'FABRICACION'

// Etapa en curso (o la siguiente por hacer), para mostrarla en el encabezado de la tarjeta.
export function etapaActual(trabajo) {
  const etapas = trabajo?.etapas || []
  return etapas.find((e) => e.estado === 'EN_PROGRESO') || etapas.find((e) => e.estado === 'PENDIENTE') || null
}
