# Copyright 2026 KMEE
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""TG-187: converte hr_payslip.l10n_br_dias_abono de integer para double precision.

Permite informar dias de abono pecuniário fracionados no recibo de férias
(por exemplo, abono rateado pela competência em gozo que atravessa o mês).
Idempotente: só altera a coluna se ainda existir como tipo diferente de
``double precision``.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(
        """
        SELECT data_type
          FROM information_schema.columns
         WHERE table_schema = current_schema()
           AND table_name = 'hr_payslip'
           AND column_name = 'l10n_br_dias_abono'
        """
    )
    row = cr.fetchone()
    if not row or row[0] == "double precision":
        return
    _logger.info(
        "TG-187: convertendo hr_payslip.l10n_br_dias_abono de %s para double precision",
        row[0],
    )
    cr.execute(
        """
        ALTER TABLE hr_payslip
        ALTER COLUMN l10n_br_dias_abono
        TYPE double precision
        USING l10n_br_dias_abono::double precision
        """
    )
