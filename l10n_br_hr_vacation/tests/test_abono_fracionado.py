# Copyright 2026 KMEE
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""TG-187: abono pecuniário fracionado (rateio pela competência) e migração 18.0.1.21.0."""

import importlib.util
from datetime import date

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import file_path

from .common import VacationCommon


@tagged("post_install", "-at_install")
class TestAbonoFracionado(VacationCommon):
    """Recibos de férias com dias de abono fracionados (ex.: 8,5 e 1,5)."""

    def _allocation(self, emp, faltas=0, date_from=None, date_to=None):
        alloc = self.env["hr.leave.allocation"].create(
            {
                "employee_id": emp.id,
                "holiday_status_id": self.leave_type_ferias.id,
                "date_from": date_from or date(2025, 1, 1),
                "date_to": date_to or date(2025, 12, 31),
            }
        )
        if faltas:
            alloc.write({"l10n_br_faltas_periodo_aquisitivo": faltas})
        alloc.action_validate()
        return alloc

    def _slip(self, emp, contract, alloc, inicio, fim, dias_gozados, dias_abono=0.0):
        return self.env["hr.payslip"].create(
            {
                "name": f"Férias {inicio} a {fim}",
                "employee_id": emp.id,
                "contract_id": contract.id,
                "struct_id": self.structure_ferias.id,
                "date_from": inicio,
                "date_to": fim,
                "l10n_br_ferias_allocation_id": alloc.id,
                "l10n_br_dias_periodo_gozado": dias_gozados,
                "l10n_br_dias_abono": dias_abono,
                "company_id": self.env.company.id,
            }
        )

    def test_gozo_atravessa_mes_abono_rateado_setembro_outubro(self):
        """Gozo de 20 dias (14/09 a 03/10) com 10 dias de abono rateados:
        17 dias + 8,5 abono em setembro; 3 dias + 1,5 abono em outubro."""
        salario = 6000.00
        diaria = salario / 30.0  # R$ 200,00/dia

        # Competência setembro (17 dias de gozo + 8,5 dias de abono)
        emp_set = self._create_employee()
        ctr_set = self._create_contract(
            emp_set, wage=salario, date_start=date(2024, 1, 1)
        )
        alloc_set = self._allocation(emp_set)
        slip_set = self._slip(
            emp_set,
            ctr_set,
            alloc_set,
            date(2026, 9, 14),
            date(2026, 9, 30),
            dias_gozados=17,
            dias_abono=8.5,
        )
        slip_set.compute_sheet()

        # Competência outubro (3 dias de gozo + 1,5 dia de abono)
        emp_out = self._create_employee()
        ctr_out = self._create_contract(
            emp_out, wage=salario, date_start=date(2024, 1, 1)
        )
        alloc_out = self._allocation(emp_out)
        slip_out = self._slip(
            emp_out,
            ctr_out,
            alloc_out,
            date(2026, 10, 1),
            date(2026, 10, 3),
            dias_gozados=3,
            dias_abono=1.5,
        )
        slip_out.compute_sheet()

        # Campos computados preservam os dias fracionados
        self.assertAlmostEqual(slip_set.l10n_br_dias_ferias_vendidas, 8.5, places=4)
        self.assertAlmostEqual(slip_out.l10n_br_dias_ferias_vendidas, 1.5, places=4)

        # Férias e 1/3
        ferias_set = self._get_line_total(slip_set, "FERIAS")
        terco_set = self._get_line_total(slip_set, "ADICIONAL_FERIAS")
        ferias_out = self._get_line_total(slip_out, "FERIAS")
        terco_out = self._get_line_total(slip_out, "ADICIONAL_FERIAS")
        self.assertAlmostEqualMoney(ferias_set, diaria * 17)
        self.assertAlmostEqualMoney(terco_set, round(ferias_set / 3, 2))
        self.assertAlmostEqualMoney(ferias_out, diaria * 3)
        self.assertAlmostEqualMoney(terco_out, round(ferias_out / 3, 2))

        # Abono e 1/3 do abono (rubricas 598 e 650)
        abono_set = self._get_line_total(slip_set, "ABONO_PECUNIARIO")
        terco_abono_set = self._get_line_total(slip_set, "ADICIONAL_ABONO")
        abono_out = self._get_line_total(slip_out, "ABONO_PECUNIARIO")
        terco_abono_out = self._get_line_total(slip_out, "ADICIONAL_ABONO")
        self.assertAlmostEqualMoney(abono_set, diaria * 8.5)  # 1700.00
        self.assertAlmostEqualMoney(terco_abono_set, round(abono_set / 3, 2))  # 566.67
        self.assertAlmostEqualMoney(abono_out, diaria * 1.5)  # 300.00
        self.assertAlmostEqualMoney(terco_abono_out, round(abono_out / 3, 2))  # 100.00
        # Soma dos abonos fecha nos 10 dias com o mesmo valor diário
        self.assertAlmostEqualMoney(abono_set + abono_out, diaria * 10)

        # Bases: abono e 1/3 do abono ficam FORA de GROSS (INSS e FGTS)
        gross_set = self._get_line_total(slip_set, "GROSS")
        gross_out = self._get_line_total(slip_out, "GROSS")
        self.assertAlmostEqualMoney(gross_set, ferias_set + terco_set)
        self.assertAlmostEqualMoney(gross_out, ferias_out + terco_out)
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_set, "FGTS"), round(gross_set * 0.08, 2)
        )
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_out, "FGTS"), round(gross_out * 0.08, 2)
        )

        # Base IRRF inclui GROSS + 1/3 do abono (COSIT 209/2021), deduzindo INSS
        inss_set = self._get_line_total(slip_set, "INSS")
        inss_out = self._get_line_total(slip_out, "INSS")
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_set, "BASE_IRRF"),
            gross_set + terco_abono_set - inss_set,
        )
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_out, "BASE_IRRF"),
            gross_out + terco_abono_out - inss_out,
        )

        # Líquido inclui férias + 1/3 + abono + 1/3 abono - INSS - IRRF
        irrf_set = self._get_line_total(slip_set, "IRRF")
        irrf_out = self._get_line_total(slip_out, "IRRF")
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_set, "NET"),
            ferias_set + terco_set + abono_set + terco_abono_set - inss_set - irrf_set,
        )
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_out, "NET"),
            ferias_out + terco_out + abono_out + terco_abono_out - inss_out - irrf_out,
        )

    def test_dizima_periodica_sem_falso_positivo_nem_residuo(self):
        """Frações cuja soma em IEEE 754 supera 10 por 1e-15 (ex.: 10*7/21 + 10*14/21)
        não podem disparar falso positivo nas validações nem deixar saldo residual."""
        emp = self._create_employee()
        contract = self._create_contract(emp, wage=3000.00, date_start=date(2024, 1, 1))
        alloc = self._allocation(emp)
        a1 = 10.0 * 14 / 21  # 6.666666666666667
        a2 = 10.0 * 7 / 21  # 3.3333333333333335 (a1 + a2 == 10.000000000000002)
        p1 = self._slip(
            emp, contract, alloc, date(2026, 2, 1), date(2026, 2, 14), 14, a1
        )
        p2 = self._slip(emp, contract, alloc, date(2026, 3, 1), date(2026, 3, 6), 6, a2)
        p1.compute_sheet()
        p2.compute_sheet()
        (p1 | p2).write({"state": "done"})
        self.assertAlmostEqualMoney(
            self._get_line_total(p1, "ABONO_PECUNIARIO")
            + self._get_line_total(p2, "ABONO_PECUNIARIO"),
            1000.00,
        )
        # Período quitado (20 gozados + 10 abono = 30): sem resíduo na rescisão
        rescisao = self.env["hr.payslip"].create(
            {
                "name": "Rescisão",
                "employee_id": emp.id,
                "contract_id": contract.id,
                "struct_id": self.structure_rescisao.id,
                "date_from": date(2026, 4, 1),
                "date_to": date(2026, 4, 15),
                "company_id": self.env.company.id,
            }
        )
        self.assertEqual(rescisao._l10n_br_ferias_vencidas_pendentes(), [])

    def test_validacoes_limites_abono_fracionado(self):
        """Validações de negativo, > 1/3 do direito, soma > 1/3 e gozo + abono > direito."""
        emp = self._create_employee()
        contract = self._create_contract(emp, wage=3000.00, date_start=date(2024, 1, 1))
        alloc30 = self._allocation(emp, faltas=0)

        # Negativo
        with self.assertRaises(ValidationError):
            self._slip(
                emp, contract, alloc30, date(2026, 2, 1), date(2026, 2, 15), 15, -0.5
            )
        # Acima de 1/3 (10 dias para 30 de direito)
        with self.assertRaises(ValidationError):
            self._slip(
                emp, contract, alloc30, date(2026, 2, 1), date(2026, 2, 15), 15, 10.1
            )
        # Gozo + abono > 30
        with self.assertRaises(ValidationError):
            self._slip(
                emp, contract, alloc30, date(2026, 2, 1), date(2026, 2, 25), 25, 5.5
            )
        # Soma do abono entre duas frações > 1/3 (6,5 + 4,0 = 10,5 > 10)
        self._slip(emp, contract, alloc30, date(2026, 2, 1), date(2026, 2, 14), 14, 6.5)
        with self.assertRaises(ValidationError):
            self._slip(
                emp, contract, alloc30, date(2026, 3, 1), date(2026, 3, 5), 5, 4.0
            )

        # Direito reduzido (24 dias -> máximo 8 dias de abono)
        emp2 = self._create_employee()
        contract2 = self._create_contract(
            emp2, wage=3000.00, date_start=date(2024, 1, 1)
        )
        alloc24 = self._allocation(emp2, faltas=10)
        with self.assertRaises(ValidationError):
            self._slip(
                emp2, contract2, alloc24, date(2026, 2, 1), date(2026, 2, 14), 14, 8.5
            )

    def test_abono_fracionado_em_dobro_periodo_vencido(self):
        """Período vencido com abono fracionado dobra os 1,5 dias e o 1/3."""
        emp = self._create_employee()
        contract = self._create_contract(emp, wage=3000.00, date_start=date(2022, 1, 1))
        # Aquisitivo 2023 -> concessivo acaba em 31/12/2024; gozo em 2026 é vencido
        alloc = self._allocation(
            emp, date_from=date(2023, 1, 1), date_to=date(2023, 12, 31)
        )
        slip = self._slip(
            emp, contract, alloc, date(2026, 10, 1), date(2026, 10, 3), 3, 1.5
        )
        slip.compute_sheet()
        self.assertAlmostEqual(slip.l10n_br_dias_abono_dobro, 1.5, places=4)
        self.assertAlmostEqualMoney(self._get_line_total(slip, "ABONO_DOBRO"), 150.00)
        self.assertAlmostEqualMoney(
            self._get_line_total(slip, "ADICIONAL_ABONO_DOBRO"), 50.00
        )

    def test_regressao_abono_inteiro_e_legado(self):
        """Casos inteiros (10 dias) e caminho legado continuam sem regressão."""
        emp = self._create_employee()
        contract = self._create_contract(emp, wage=3000.00, date_start=date(2024, 1, 1))
        alloc = self._allocation(emp)
        slip_int = self._slip(
            emp, contract, alloc, date(2026, 5, 1), date(2026, 5, 20), 20, 10
        )
        slip_int.compute_sheet()
        self.assertEqual(slip_int.l10n_br_dias_ferias_vendidas, 10)
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_int, "ABONO_PECUNIARIO"), 1000.00
        )
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_int, "ADICIONAL_ABONO"), 333.33
        )

        # Caminho legado (sem alocação)
        emp2 = self._create_employee()
        contract2 = self._create_contract(
            emp2, wage=3000.00, date_start=date(2024, 1, 1)
        )
        slip_leg = self.env["hr.payslip"].create(
            {
                "name": "Férias legado",
                "employee_id": emp2.id,
                "contract_id": contract2.id,
                "struct_id": self.structure_ferias.id,
                "date_from": date(2026, 5, 1),
                "date_to": date(2026, 5, 20),
                "l10n_br_abono_pecuniario": True,
                "company_id": self.env.company.id,
            }
        )
        slip_leg.compute_sheet()
        self.assertEqual(slip_leg.l10n_br_dias_ferias_vendidas, 10)
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_leg, "ABONO_PECUNIARIO"), 1000.00
        )

    def test_migracao_18_0_1_21_0_converte_integer_para_double_precision(self):
        """A pre-migration 18.0.1.21.0 é idempotente e converte integer para float."""
        caminho = file_path(
            "l10n_br_hr_vacation/migrations/18.0.1.21.0/pre-migration.py"
        )
        spec = importlib.util.spec_from_file_location("mig_187", caminho)
        modulo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(modulo)

        def _tipo_coluna():
            self.env.cr.execute(
                """
                SELECT data_type
                  FROM information_schema.columns
                 WHERE table_schema = current_schema()
                   AND table_name = 'hr_payslip'
                   AND column_name = 'l10n_br_dias_abono'
                """
            )
            return self.env.cr.fetchone()[0]

        # Já está em double precision: rodar não faz nada (idempotente)
        self.assertEqual(_tipo_coluna(), "double precision")
        modulo.migrate(self.env.cr, "18.0.1.20.0")
        self.assertEqual(_tipo_coluna(), "double precision")

        # Simula banco antigo (coluna integer) com valor gravado
        emp = self._create_employee()
        contract = self._create_contract(emp, wage=3000.00, date_start=date(2024, 1, 1))
        alloc = self._allocation(emp)
        slip = self._slip(
            emp, contract, alloc, date(2026, 6, 1), date(2026, 6, 20), 20, 10
        )
        self.env.flush_all()
        self.env.cr.execute(
            """
            ALTER TABLE hr_payslip
            ALTER COLUMN l10n_br_dias_abono
            TYPE integer
            USING l10n_br_dias_abono::integer
            """
        )
        self.assertEqual(_tipo_coluna(), "integer")
        modulo.migrate(self.env.cr, "18.0.1.20.0")
        self.assertEqual(_tipo_coluna(), "double precision")
        self.env.cr.execute(
            "SELECT l10n_br_dias_abono FROM hr_payslip WHERE id = %s", (slip.id,)
        )
        self.assertEqual(self.env.cr.fetchone()[0], 10.0)
