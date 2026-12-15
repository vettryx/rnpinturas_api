"""
==============================================================================
Módulo: Modelos de Pedidos (Orders Models)
Caminho: apps/orders/models.py
==============================================================================

Define a entidade central de pedidos (Order) da RN Pinturas
e suas relações com materiais e serviços.
"""

from django.db import models

from clients.models import Client
from common.models import AuxStatus, AuxUnitMeasure, NoteBase
from materials.models import Material
from rooms.models import Room, RoomPart
from services.models import Service


class Order(NoteBase):
    """
    Cadastro de Pedidos (Ex: Orçamento, Ordem de Serviço).
    Tabela: orders
    """

    # Constante para o linter (4 do ano + min 1 da sequência)
    MIN_CODE_LENGTH = 5

    order_code = models.CharField(
        max_length=10,
        unique=True,
        blank=True,
        verbose_name="Código do Pedido"
    )
    client = models.ForeignKey(Client, on_delete=models.PROTECT, verbose_name="Cliente")
    issue_date = models.DateField(blank=True, null=True, verbose_name="Data de Emissão")
    due_date = models.DateField(blank=True, null=True, verbose_name="Data de Vencimento")
    lead_time = models.IntegerField(blank=True, null=True, verbose_name="Prazo (Dias)")
    status = models.ForeignKey(AuxStatus, on_delete=models.PROTECT, verbose_name="Status")

    class Meta:
        verbose_name = "Pedido"
        verbose_name_plural = "Pedidos"
        db_table = "orders"
        ordering = ["-issue_date", "-id"]

    def __str__(self):
        return f"{self.formatted_code} - {self.client}"

    def save(self, *args, **kwargs):
        # Geração do Código Sequencial Anual (Bruto: 20250001)
        if not self.order_code:
            current_year = self.issue_date.year
            last_order = Order.objects.filter(issue_date__year=current_year).order_by('id').last()

            if last_order and last_order.order_code:
                # Pega do 5º caractere em diante e converte pra somar
                last_sequence = int(last_order.order_code[4:])
                new_sequence = last_sequence + 1
            else:
                new_sequence = 1

            # Salva sem o hífen: 20250001
            self.order_code = f"{current_year}{new_sequence:04d}"

        super().save(*args, **kwargs)

    # Propriedade para o Código do Pedido formatado (Ex: 2025-0001)
    @property
    def formatted_code(self):
        """Retorna o código formatado para o usuário: 2025-0001"""
        if self.order_code and len(self.order_code) >= self.MIN_CODE_LENGTH:
            ano = self.order_code[:4]
            sequencial = self.order_code[4:]
            return f"{ano}-{sequencial}"
        return self.order_code

    # Propriedades para os Serviços (Líquido, Bruto, Descontos)
    @property
    def net_services(self):
        """Total Líquido dos Serviços"""
        return sum((s.total_price or 0) for s in self.services.all())

    # Propriedade para o Total de Descontos nos Serviços
    @property
    def discount_services(self):
        """Total de Descontos nos Serviços"""
        return sum((s.discount or 0) for s in self.services.all())

    # Propriedade para o Total Bruto dos Serviços (Líquido + Descontos)
    @property
    def gross_services(self):
        """Total Bruto dos Serviços (Líquido + Descontos)"""
        return self.net_services + self.discount_services

    # Propriedades para os Materiais (Líquido, Bruto, Descontos)
    @property
    def net_materials(self):
        """Total Líquido dos Materiais"""
        return sum((m.total_price or 0) for m in self.materials.all())

    # Propriedade para o Total de Descontos nos Materiais
    @property
    def discount_materials(self):
        """Total de Descontos nos Materiais"""
        return sum((m.discount or 0) for m in self.materials.all())

    # Propriedade para o Total Bruto dos Materiais (Líquido + Descontos)
    @property
    def gross_materials(self):
        """Total Bruto dos Materiais (Líquido + Descontos)"""
        return self.net_materials + self.discount_materials

    # Propriedade para a Soma Total de Descontos (Serviços + Materiais)
    @property
    def total_discounts(self):
        """Soma de todos os descontos (Serviços + Materiais)"""
        return self.discount_services + self.discount_materials

    # Propriedade para o Total Geral Líquido do Pedido (a ser pago pelo cliente)
    @property
    def grand_total(self):
        """Total Geral Líquido do Pedido a ser pago pelo cliente"""
        return self.net_services + self.net_materials


class OrderMaterial(NoteBase):
    """
    Tabela: orders_materials
    """
    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name="materials", verbose_name="Pedido"
    )
    material = models.ForeignKey(Material, on_delete=models.PROTECT, verbose_name="Material")
    unit_measure = models.ForeignKey(
        AuxUnitMeasure, on_delete=models.PROTECT, verbose_name="Unidade Medida"
    )
    quantity = models.DecimalField(
        max_digits=10, decimal_places=2, default=0.00, verbose_name="Quantidade"
    )
    price = models.DecimalField(
        max_digits=10, decimal_places=2, default=0.00, verbose_name="Preço Unitário"
    )
    discount = models.DecimalField(
        max_digits=10, decimal_places=2, default=0.00, verbose_name="Desconto"
    )

    @property
    def total_price(self):
        return (self.quantity * self.price) - self.discount

    class Meta:
        verbose_name = "Material do Pedido"
        verbose_name_plural = "Materiais do Pedido"
        db_table = "orders_materials"

    def __str__(self):
        return f"{self.material} ({self.quantity})"


class OrderService(NoteBase):
    """
    Tabela: orders_services
    """
    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name="services", verbose_name="Pedido"
    )
    service = models.ForeignKey(Service, on_delete=models.PROTECT, verbose_name="Serviço")
    room = models.ForeignKey(Room, on_delete=models.PROTECT, verbose_name="Ambiente")
    room_identifier = models.CharField(
            max_length=50, blank=True, verbose_name="Identificador do Ambiente"
        )
    room_part = models.ForeignKey(
        RoomPart, on_delete=models.PROTECT, verbose_name="Parte do Ambiente"
    )
    quantity = models.DecimalField(
        max_digits=10, decimal_places=2, default=0.00, verbose_name="Quantidade"
    )
    price = models.DecimalField(
        max_digits=10, decimal_places=2, default=0.00, verbose_name="Preço Unitário"
    )
    discount = models.DecimalField(
        max_digits=10, decimal_places=2, default=0.00, verbose_name="Desconto"
    )

    @property
    def total_price(self):
        return (self.quantity * self.price) - self.discount

    @property
    def room_display_name(self):
        if self.room_identifier:
            return f"{self.room.name} {self.room_identifier}"
        return self.room.name

    class Meta:
        verbose_name = "Serviço do Pedido"
        verbose_name_plural = "Serviços do Pedido"
        db_table = "orders_services"

    def __str__(self):
        return f"{self.service} - {self.room_display_name}"
