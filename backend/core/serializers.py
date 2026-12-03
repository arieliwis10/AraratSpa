from rest_framework import serializers
from .models import (
    Usuario, Empresa, Responsable, TrabajoMaestranza, MaterialUsado, FotoTrabajo,
    ComentarioTrabajo, SolicitudMaterial, Maquina, CategoriaMaquina, ReservaMaquina,
    ProductoFerreteria, PedidoFerreteria, ItemPedidoFerreteria,
    ProductoFlexible, FlexibleDetalle, ProductoGas, PedidoGas, ItemPedidoGas,
    Cotizacion, TareaAgenda, PushSubscription, HistorialEliminacion,
    EtapaProyecto, EntradaBitacora, ArchivoBitacora
)


class ResponsableSerializer(serializers.ModelSerializer):
    class Meta:
        model = Responsable
        fields = ['id', 'empresa', 'nombre', 'telefono', 'email']


class EmpresaSerializer(serializers.ModelSerializer):
    responsables = ResponsableSerializer(many=True, read_only=True)

    class Meta:
        model = Empresa
        fields = ['id', 'nombre', 'rut', 'responsables', 'email']


class UsuarioSerializer(serializers.ModelSerializer):
    empresa_nombre = serializers.CharField(source='empresa.nombre', read_only=True, default=None)

    class Meta:
        model = Usuario
        fields = ['id', 'username', 'email', 'first_name', 'last_name', 'rol', 'telefono', 'empresa', 'empresa_nombre']


class UsuarioCreateSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, required=False, allow_blank=True)

    class Meta:
        model = Usuario
        fields = ['id', 'username', 'email', 'first_name', 'last_name', 'rol', 'telefono', 'empresa', 'password']

    def create(self, validated_data):
        password = validated_data.pop('password')
        usuario = Usuario(**validated_data)
        usuario.set_password(password)
        usuario.save()
        return usuario

    def update(self, instance, validated_data):
        password = validated_data.pop('password', None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if password:
            instance.set_password(password)
        instance.save()
        return instance


class MaterialUsadoSerializer(serializers.ModelSerializer):
    class Meta:
        model = MaterialUsado
        fields = ['id', 'trabajo', 'nombre', 'cantidad', 'created_at']
        read_only_fields = ['trabajo']


class ComentarioTrabajoSerializer(serializers.ModelSerializer):
    autor_nombre = serializers.SerializerMethodField()
    autor_rol = serializers.CharField(source='autor.rol', read_only=True)
    responsable_nombre = serializers.CharField(source='responsable.nombre', read_only=True, default=None)

    class Meta:
        model = ComentarioTrabajo
        fields = [
            'id', 'trabajo', 'autor', 'autor_nombre', 'autor_rol',
            'responsable', 'responsable_nombre', 'mensaje', 'created_at', 'visto_admin'
        ]
        read_only_fields = ['trabajo', 'autor']

    def get_autor_nombre(self, obj):
        nombre_completo = f"{obj.autor.first_name} {obj.autor.last_name}".strip()
        return nombre_completo or obj.autor.username


class SolicitudMaterialSerializer(serializers.ModelSerializer):
    trabajo_descripcion = serializers.CharField(source='trabajo.descripcion', read_only=True, default=None)
    trabajo_categoria = serializers.CharField(source='trabajo.get_categoria_display', read_only=True, default=None)
    trabajo_correlativo = serializers.IntegerField(source='trabajo.correlativo', read_only=True, default=None)
    cliente_nombre = serializers.CharField(source='trabajo.cliente.username', read_only=True, default=None)
    empresa_nombre = serializers.CharField(source='trabajo.cliente.empresa.nombre', read_only=True, default=None)
    solicitante_nombre = serializers.CharField(source='solicitante.username', read_only=True, default=None)

    class Meta:
        model = SolicitudMaterial
        fields = [
            'id', 'trabajo', 'trabajo_descripcion', 'trabajo_categoria', 'trabajo_correlativo',
            'cliente_nombre', 'empresa_nombre', 'solicitante', 'solicitante_nombre',
            'descripcion', 'estado', 'lugar_compra', 'created_at', 'resuelto_en'
        ]
        read_only_fields = ['solicitante']

class ProductoFlexibleSerializer(serializers.ModelSerializer):
    stock_bajo = serializers.ReadOnlyField()
    categoria_display = serializers.CharField(source='get_categoria_display', read_only=True)

    class Meta:
        model = ProductoFlexible
        fields = [
            'id', 'categoria', 'categoria_display', 'nombre', 'diametro', 'unidad_medida',
            'precio', 'stock_actual', 'stock_minimo', 'stock_bajo', 'activo', 'created_at',
        ]


class FlexibleDetalleSerializer(serializers.ModelSerializer):
    precio_sugerido = serializers.SerializerMethodField()
    manguera_info = ProductoFlexibleSerializer(source='manguera', read_only=True)
    terminal_entrada_info = ProductoFlexibleSerializer(source='terminal_entrada', read_only=True)
    terminal_salida_info = ProductoFlexibleSerializer(source='terminal_salida', read_only=True)
    ferula_info = ProductoFlexibleSerializer(source='ferula', read_only=True)
    prensado_info = ProductoFlexibleSerializer(source='prensado', read_only=True)

    class Meta:
        model = FlexibleDetalle
        fields = [
            'id', 'trabajo',
            'manguera', 'manguera_info', 'largo_metros',
            'terminal_entrada', 'terminal_entrada_info',
            'terminal_salida', 'terminal_salida_info',
            'ferula', 'ferula_info',
            'prensado', 'prensado_info',
            'cantidad_ferulas', 'precio_total', 'precio_sugerido',
        ]
        read_only_fields = ['trabajo']

    def get_precio_sugerido(self, obj):
        return obj.calcular_precio_sugerido()

    def validate(self, data):
        cantidad = data.get('cantidad_ferulas', getattr(self.instance, 'cantidad_ferulas', None))
        entrada = data.get('terminal_entrada', getattr(self.instance, 'terminal_entrada', None))
        salida = data.get('terminal_salida', getattr(self.instance, 'terminal_salida', None))

        if cantidad is not None and ('terminal_entrada' in data or 'terminal_salida' in data or 'cantidad_ferulas' in data):
            if cantidad == 2 and not (entrada and salida):
                raise serializers.ValidationError('Con manguera completa (2 férulas) debes indicar el terminal de entrada y de salida.')
            if cantidad == 1 and not (entrada or salida):
                raise serializers.ValidationError('Con arreglo de un lado (1 férula) debes indicar el terminal usado.')

        return data


class FotoTrabajoSerializer(serializers.ModelSerializer):
    class Meta:
        model = FotoTrabajo
        fields = ['id', 'imagen', 'created_at']


class EtapaProyectoSerializer(serializers.ModelSerializer):
    class Meta:
        model = EtapaProyecto
        fields = ['id', 'nombre', 'orden', 'estado', 'fecha_completada', 'created_at']
        read_only_fields = ['fecha_completada']


class ArchivoBitacoraSerializer(serializers.ModelSerializer):
    class Meta:
        model = ArchivoBitacora
        fields = ['id', 'drive_id', 'nombre', 'mime_type', 'tamano', 'tipo', 'created_at']


class EntradaBitacoraSerializer(serializers.ModelSerializer):
    autor_nombre = serializers.SerializerMethodField()
    autor_rol = serializers.CharField(source='autor.rol', read_only=True)
    responsable_nombre = serializers.CharField(source='responsable.nombre', read_only=True, default=None)
    etapa_nombre = serializers.CharField(source='etapa.nombre', read_only=True, default=None)
    archivos = ArchivoBitacoraSerializer(many=True, read_only=True)

    class Meta:
        model = EntradaBitacora
        fields = [
            'id', 'trabajo', 'autor', 'autor_nombre', 'autor_rol', 'responsable', 'responsable_nombre',
            'etapa', 'etapa_nombre', 'texto', 'interna', 'visto_admin', 'archivos', 'created_at',
        ]
        read_only_fields = fields

    def get_autor_nombre(self, obj):
        nombre_completo = f"{obj.autor.first_name} {obj.autor.last_name}".strip()
        return nombre_completo or obj.autor.username


class TrabajoMaestranzaSerializer(serializers.ModelSerializer):
    cliente_nombre = serializers.CharField(source='cliente.username', read_only=True)
    empresa_nombre = serializers.CharField(source='cliente.empresa.nombre', read_only=True, default=None)
    responsable_nombre = serializers.CharField(source='responsable.nombre', read_only=True, default=None)
    asignado_a_nombre = serializers.CharField(source='asignado_a.username', read_only=True, default=None)
    categoria_display = serializers.CharField(source='get_categoria_display', read_only=True)
    estado_display = serializers.CharField(source='get_estado_display', read_only=True)
    materiales = MaterialUsadoSerializer(many=True, read_only=True)
    comentarios = ComentarioTrabajoSerializer(many=True, read_only=True)
    detalle_flexible = FlexibleDetalleSerializer(read_only=True)
    fotos = FotoTrabajoSerializer(many=True, read_only=True)
    estado_cotizacion = serializers.SerializerMethodField()
    numero_factura = serializers.SerializerMethodField()
    fecha_factura = serializers.SerializerMethodField()
    folio_cotizacion = serializers.SerializerMethodField()
    eliminado_por_nombre = serializers.SerializerMethodField()
    etapas = EtapaProyectoSerializer(many=True, read_only=True)
    bitacora_sin_ver = serializers.SerializerMethodField()

    class Meta:
        model = TrabajoMaestranza
        fields = [
            'id', 'correlativo', 'cliente', 'cliente_nombre', 'empresa_nombre',
            'responsable', 'responsable_nombre', 'asignado_a', 'asignado_a_nombre',
            'categoria', 'categoria_display', 'descripcion', 'centro_costo', 'foto', 'fotos',
            'aprobado', 'estado', 'estado_display', 'avance', 'tiempo_entrega',
            'modalidad_entrega', 'direccion_entrega', 'retrasado', 'motivo_retraso',
            'fecha_retraso', 'materiales', 'comentarios', 'created_at', 'updated_at', 'detalle_flexible',
            'fecha_termino', 'estado_cotizacion', 'numero_factura', 'fecha_factura',
            'folio_cotizacion', 'eliminado_en', 'eliminado_por_nombre',
            'etapas', 'bitacora_sin_ver',
        ]
        read_only_fields = ['cliente', 'correlativo', 'fecha_termino', 'eliminado_en']

    # Entradas de la bitácora (Fabricación) que el cliente subió y el admin
    # aún no revisa. En el listado viene anotado desde get_queryset.
    def get_bitacora_sin_ver(self, obj):
        anotado = getattr(obj, 'bitacora_sin_ver_anotado', None)
        if anotado is not None:
            return anotado
        if obj.categoria != TrabajoMaestranza.Categoria.FABRICACION:
            return 0
        return obj.bitacora.filter(visto_admin=False).count()

    def get_eliminado_por_nombre(self, obj):
        usuario = obj.eliminado_por
        if not usuario:
            return None
        return f"{usuario.first_name} {usuario.last_name}".strip() or usuario.username

    # El color del trabajo en el panel admin replica el de sus cotizaciones:
    # FACTURADA (azul) si alguna tiene factura, BLOQUEADA (verde) si alguna
    # está bloqueada, DESBLOQUEADA si todas están abiertas, None si no tiene.
    # Se recorre en Python para aprovechar el prefetch de 'cotizaciones'.
    def get_estado_cotizacion(self, obj):
        cotizaciones = list(obj.cotizaciones.all())
        if not cotizaciones:
            return None
        if any(c.numero_factura for c in cotizaciones):
            return 'FACTURADA'
        if any(c.bloqueada for c in cotizaciones):
            return 'BLOQUEADA'
        return 'DESBLOQUEADA'

    def get_numero_factura(self, obj):
        facturas = [c.numero_factura for c in obj.cotizaciones.all() if c.numero_factura]
        return ', '.join(facturas) or None

    def get_fecha_factura(self, obj):
        fechas = [c.fecha_factura for c in obj.cotizaciones.all() if c.numero_factura and c.fecha_factura]
        return max(fechas) if fechas else None

    # Folio(s) de la(s) cotización(es) del trabajo, para mostrarlo en las
    # tarjetas de Terminados (admin y cliente).
    def get_folio_cotizacion(self, obj):
        folios = [c.folio for c in obj.cotizaciones.all() if c.folio]
        return ', '.join(folios) or None

    def validate(self, data):
        # Solo exige responsable al crear un trabajo nuevo (no al editar/actualizar uno existente)
        if self.instance is None and not data.get('responsable'):
            raise serializers.ValidationError({
                'responsable': 'Debes indicar quién de tu empresa encarga este trabajo.'
            })
        return data


class CategoriaMaquinaSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategoriaMaquina
        fields = ['id', 'nombre', 'imagen', 'activa', 'orden']


class MaquinaSerializer(serializers.ModelSerializer):
    categoria_nombre = serializers.CharField(source='categoria_fk.nombre', read_only=True, default=None)
    categoria_imagen = serializers.ImageField(source='categoria_fk.imagen', read_only=True, default=None)
    categoria_activa = serializers.BooleanField(source='categoria_fk.activa', read_only=True, default=None)

    class Meta:
        model = Maquina
        fields = [
            'id', 'nombre',
            'categoria_fk', 'categoria_nombre', 'categoria_imagen', 'categoria_activa',
            'descripcion', 'imagen', 'precio_hora', 'precio_dia', 'precio_semana',
            'precio_mes', 'precio_despacho', 'activo',
        ]

class ReservaMaquinaSerializer(serializers.ModelSerializer):
    maquina_nombre = serializers.CharField(source='maquina.nombre', read_only=True)
    cliente_nombre = serializers.CharField(source='cliente.username', read_only=True)
    empresa = serializers.IntegerField(source='cliente.empresa.id', read_only=True, default=None)
    empresa_nombre = serializers.CharField(source='cliente.empresa.nombre', read_only=True, default=None)
    responsable_nombre = serializers.CharField(source='responsable.nombre', read_only=True, default=None)

    class Meta:
        model = ReservaMaquina
        fields = [
            'id', 'maquina', 'maquina_nombre', 'cliente', 'cliente_nombre',
            'empresa', 'empresa_nombre',
            'responsable', 'responsable_nombre',
            'fecha_inicio', 'fecha_fin', 'modalidad_entrega', 'direccion_entrega',
            'estado', 'visto', 'dias', 'tarifa_aplicada', 'precio_neto', 'precio_despacho', 'iva', 'precio_total',
            'terminos_aceptados', 'fecha_aceptacion_terminos',
            'created_at'
        ]
        read_only_fields = [
            'cliente', 'estado', 'visto', 'dias', 'tarifa_aplicada',
            'precio_neto', 'precio_despacho', 'iva', 'precio_total',
            'fecha_aceptacion_terminos',
        ]

    def validate(self, data):
        if self.instance is None and not data.get('responsable'):
            raise serializers.ValidationError({
                'responsable': 'Debes indicar quién de tu empresa encarga este arriendo.'
            })
        if self.instance is None and not data.get('terminos_aceptados'):
            raise serializers.ValidationError({
                'terminos_aceptados': 'Debes aceptar los términos y condiciones para reservar.'
            })
        return data

class ProductoFerreteriaSerializer(serializers.ModelSerializer):
    categoria_display = serializers.CharField(source='get_categoria_display', read_only=True)

    class Meta:
        model = ProductoFerreteria
        fields = ['id', 'nombre', 'sku', 'descripcion', 'categoria', 'categoria_display', 'precio', 'imagen', 'activo']

class ItemPedidoFerreteriaSerializer(serializers.ModelSerializer):
    class Meta:
        model = ItemPedidoFerreteria
        fields = ['id', 'producto', 'nombre', 'sku', 'precio', 'cantidad']


class PedidoFerreteriaSerializer(serializers.ModelSerializer):
    cliente_nombre = serializers.CharField(source='cliente.username', read_only=True)
    empresa = serializers.IntegerField(source='cliente.empresa.id', read_only=True, default=None)
    empresa_nombre = serializers.CharField(source='cliente.empresa.nombre', read_only=True, default=None)
    responsable_nombre = serializers.CharField(source='responsable.nombre', read_only=True, default=None)
    categoria_display = serializers.CharField(source='get_categoria_display', read_only=True)
    estado_display = serializers.CharField(source='get_estado_display', read_only=True)
    items = ItemPedidoFerreteriaSerializer(many=True, read_only=True)

    class Meta:
        model = PedidoFerreteria
        fields = [
            'id', 'cliente', 'cliente_nombre', 'empresa', 'empresa_nombre',
            'responsable', 'responsable_nombre', 'categoria', 'categoria_display',
            'centro_costo', 'estado', 'estado_display', 'items', 'created_at'
        ]
        read_only_fields = ['cliente', 'estado']


class ProductoGasSerializer(serializers.ModelSerializer):
    tipo_display = serializers.CharField(source='get_tipo_display', read_only=True)
    stock_bajo = serializers.ReadOnlyField()

    class Meta:
        model = ProductoGas
        fields = ['id', 'tipo', 'tipo_display', 'nombre', 'precio', 'stock_actual', 'stock_minimo', 'stock_bajo', 'activo', 'created_at']


class ItemPedidoGasSerializer(serializers.ModelSerializer):
    class Meta:
        model = ItemPedidoGas
        fields = ['id', 'producto', 'nombre', 'precio', 'cantidad']


class PedidoGasSerializer(serializers.ModelSerializer):
    cliente_nombre = serializers.CharField(source='cliente.username', read_only=True)
    empresa = serializers.IntegerField(source='cliente.empresa.id', read_only=True, default=None)
    empresa_nombre = serializers.CharField(source='cliente.empresa.nombre', read_only=True, default=None)
    responsable_nombre = serializers.CharField(source='responsable.nombre', read_only=True, default=None)
    estado_display = serializers.CharField(source='get_estado_display', read_only=True)
    items = ItemPedidoGasSerializer(many=True, read_only=True)

    class Meta:
        model = PedidoGas
        fields = [
            'id', 'cliente', 'cliente_nombre', 'empresa', 'empresa_nombre',
            'responsable', 'responsable_nombre', 'centro_costo',
            'estado', 'estado_display', 'items', 'created_at'
        ]
        read_only_fields = ['cliente', 'estado']


class TareaAgendaSerializer(serializers.ModelSerializer):
    asignado_a_nombre = serializers.CharField(source='asignado_a.username', read_only=True, default=None)
    trabajo_categoria_display = serializers.CharField(source='trabajo.get_categoria_display', read_only=True, default=None)
    trabajo_correlativo = serializers.IntegerField(source='trabajo.correlativo', read_only=True, default=None)
    trabajo_empresa_nombre = serializers.CharField(source='trabajo.cliente.empresa.nombre', read_only=True, default=None)

    class Meta:
        model = TareaAgenda
        fields = [
            'id', 'titulo', 'descripcion', 'fecha', 'hora',
            'asignado_a', 'asignado_a_nombre',
            'trabajo', 'trabajo_categoria_display', 'trabajo_correlativo', 'trabajo_empresa_nombre',
            'completada', 'created_at', 'updated_at',
        ]


class CotizacionSerializer(serializers.ModelSerializer):
    empresa_nombre = serializers.CharField(source='empresa.nombre', read_only=True, default=None)
    # Se usa el email del Usuario (cliente) logueado que pertenece a esa
    # Empresa — es el correo real de contacto, no el de Empresa.email (ese
    # campo no se está usando/cargando). Mismo criterio que enviar_correo
    # en views.py, para que el frontend no bloquee el botón de envío por
    # un campo que nunca se llena a mano.
    empresa_email = serializers.SerializerMethodField()
    trabajo_categoria_display = serializers.CharField(source='trabajo.get_categoria_display', read_only=True, default=None)
    trabajo_correlativo = serializers.IntegerField(source='trabajo.correlativo', read_only=True, default=None)
    reserva_maquina_maquina_nombre = serializers.CharField(source='reserva_maquina.maquina.nombre', read_only=True, default=None)
    reserva_maquina_fecha_inicio = serializers.DateField(source='reserva_maquina.fecha_inicio', read_only=True, default=None)
    reserva_maquina_fecha_fin = serializers.DateField(source='reserva_maquina.fecha_fin', read_only=True, default=None)
    pedido_ferreteria_categoria_display = serializers.CharField(source='pedido_ferreteria.get_categoria_display', read_only=True, default=None)
    # Acepta también trabajos en la papelera: al editar una cotización el
    # frontend reenvía su trabajo, y no debe fallar porque el trabajo se haya
    # eliminado. (Por defecto usaría TrabajoMaestranza.objects, que los oculta.)
    trabajo = serializers.PrimaryKeyRelatedField(
        queryset=TrabajoMaestranza.todos.all(), allow_null=True, required=False
    )
    eliminado_por_nombre = serializers.SerializerMethodField()
    # Las mismas fotos del trabajo de Maestranza, para mostrarlas en la
    # tarjeta de la cotización.
    trabajo_fotos = serializers.SerializerMethodField()

    class Meta:
        model = Cotizacion
        fields = [
            'id', 'trabajo', 'trabajo_categoria_display', 'trabajo_correlativo',
            'reserva_maquina', 'reserva_maquina_maquina_nombre',
            'reserva_maquina_fecha_inicio', 'reserva_maquina_fecha_fin',
            'pedido_ferreteria', 'pedido_ferreteria_categoria_display',
            'pedido_gas',
            'empresa', 'empresa_nombre', 'empresa_email', 'cliente_email',
            'folio', 'orden_trabajo_manual', 'obra', 'mandante', 'lugar_trabajo',
            'validez_dias', 'items', 'notas', 'subtotal', 'iva', 'total', 'created_at',
            'bloqueada', 'numero_factura', 'fecha_factura',
            'eliminado_en', 'eliminado_por_nombre', 'trabajo_fotos',
        ]
        # bloqueo/factura solo cambian por sus acciones dedicadas (desbloquear
        # con clave, registrar_factura), nunca por un PATCH normal.
        read_only_fields = ['created_at', 'bloqueada', 'numero_factura', 'fecha_factura', 'eliminado_en']

    def get_trabajo_fotos(self, obj):
        if not obj.trabajo:
            return []
        return FotoTrabajoSerializer(obj.trabajo.fotos.all(), many=True, context=self.context).data

    def get_eliminado_por_nombre(self, obj):
        usuario = obj.eliminado_por
        if not usuario:
            return None
        return f"{usuario.first_name} {usuario.last_name}".strip() or usuario.username

    def get_empresa_email(self, obj):
        if not obj.empresa:
            return None
        if obj.empresa.email:
            return obj.empresa.email
        # Se filtra en Python (no con .exclude()) para aprovechar el
        # prefetch_related('empresa__clientes') del ViewSet; ordenado por pk
        # igual que hacía .first().
        clientes = sorted(obj.empresa.clientes.all(), key=lambda c: c.pk)
        cliente = next((c for c in clientes if c.email), None)
        return cliente.email if cliente else None


class PushSubscriptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = PushSubscription
        fields = ['endpoint', 'p256dh', 'auth']

class HistorialEliminacionSerializer(serializers.ModelSerializer):
    eliminado_por_nombre = serializers.SerializerMethodField()

    class Meta:
        model = HistorialEliminacion
        fields = [
            'id', 'tipo', 'descripcion', 'detalle', 'eliminado_por_nombre', 'fecha',
            'restaurado_en', 'recuperacion',
        ]

    recuperacion = serializers.SerializerMethodField()
    detalle = serializers.SerializerMethodField()

    def get_detalle(self, obj):
        detalle = dict(obj.detalle or {})
        # Trabajos borrados antes de guardar 'orden_trabajo': se saca del
        # texto de la descripción ("#12 Soldadura - Empresa", etc.).
        if obj.tipo == 'Trabajo de Maestranza' and not detalle.get('orden_trabajo'):
            from .views import parsear_descripcion_trabajo
            partes = parsear_descripcion_trabajo(obj.descripcion)
            if partes:
                detalle['orden_trabajo'] = f"#{partes[0]} {partes[1]}"
        # Cotizaciones eliminadas cuando su orden de trabajo se guardaba como
        # "Soldadura #12": se muestra "#12 Soldadura". Solo si es una
        # categoría de maestranza (no se tocan las escritas a mano).
        orden = detalle.get('orden_trabajo')
        if obj.tipo == 'Cotización' and isinstance(orden, str):
            import re
            m = re.match(r'^(?P<cat>.+?)\s+#(?P<n>\d+)$', orden.strip())
            etiquetas = {str(label) for _, label in TrabajoMaestranza.Categoria.choices}
            if m and m.group('cat') in etiquetas:
                detalle['orden_trabajo'] = f"#{m.group('n')} {m.group('cat')}"
        return detalle

    def get_recuperacion(self, obj):
        """Datos para el botón "Recuperar" (trabajos de maestranza y cotizaciones aún no recuperados)."""
        from .views import info_recuperacion
        return info_recuperacion(obj)

    def get_eliminado_por_nombre(self, obj):
        if not obj.eliminado_por:
            return 'Usuario eliminado'
        nombre = f"{obj.eliminado_por.first_name} {obj.eliminado_por.last_name}".strip()
        return nombre or obj.eliminado_por.username