import EtapasProyecto from './EtapasProyecto'
import BitacoraProyecto from './BitacoraProyecto'
import { esProyectoFabricacion } from '../../utils/proyectoFabricacion'

// Panel completo de un proyecto de Fabricación: etapas + bitácora con archivos en Drive.
export default function ProyectoFabricacion({
  trabajo, esAdmin, usuarioId, responsables, responsableActivo, onTrabajoActualizado,
}) {
  if (!esProyectoFabricacion(trabajo)) return null
  return (
    <>
      <EtapasProyecto trabajo={trabajo} esAdmin={esAdmin} onTrabajoActualizado={onTrabajoActualizado} />
      <BitacoraProyecto
        trabajo={trabajo}
        esAdmin={esAdmin}
        usuarioId={usuarioId}
        responsables={responsables}
        responsableActivo={responsableActivo}
      />
    </>
  )
}
