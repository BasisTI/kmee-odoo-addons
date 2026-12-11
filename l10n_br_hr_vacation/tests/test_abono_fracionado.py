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
        """Gozo de 20 dias (14/09 a 03/10) com 10 dias de abono rateados no mesmo
        empregado, contrato e alocação: 17+8,5 em setembro e 3+1,5 em outubro."""
        salario = 6000.00
        diaria = salario / 30.0  # R$ 200,00/dia

        emp = self._create_employee()
        ctr = self._create_contract(emp, wage=salario, date_start=date(2024, 1, 1))
        alloc = self._allocation(emp)

        # Competência setembro (17 dias de gozo + 8,5 dias de abono)
        slip_set = self._slip(
            emp,
            ctr,
            alloc,
            date(2026, 9, 14),
            date(2026, 9, 30),
            dias_gozados=17,
            dias_abono=8.5,
        )
        # Competência outubro (3 dias de gozo + 1,5 dia de abono) na MESMA alocação
        slip_out = self._slip(
            emp,
            ctr,
            alloc,
            date(2026, 10, 1),
            date(2026, 10, 3),
            dias_gozados=3,
            dias_abono=1.5,
        )
        slip_set.compute_sheet()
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

    def test_gozo_atravessa_mes_ordem_inversa_mesma_alocacao(self):
        """Lançar outubro (3+1,5) antes de setembro (17+8,5) na mesma alocação
        também é aceito como um único bloco contínuo de 20 dias."""
        emp = self._create_employee()
        ctr = self._create_contract(emp, wage=6000.00, date_start=date(2024, 1, 1))
        alloc = self._allocation(emp)
        slip_out = self._slip(
            emp, ctr, alloc, date(2026, 10, 1), date(2026, 10, 3), 3, 1.5
        )
        slip_set = self._slip(
            emp, ctr, alloc, date(2026, 9, 14), date(2026, 9, 30), 17, 8.5
        )
        slip_out.compute_sheet()
        slip_set.compute_sheet()
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_set, "ABONO_PECUNIARIO")
            + self._get_line_total(slip_out, "ABONO_PECUNIARIO"),
            2000.00,
        )

    def test_virada_concessivo_abono_nao_dobra_em_recibos_contiguos(self):
        """Gozo contínuo de 17/09 a 06/10/2026 com fim do concessivo em 30/09/2026:
        como o gozo começou dentro do concessivo, o abono de outubro é simples
        (ABONO_DOBRO=0) e só os 6 dias de gozo em outubro dobram."""
        emp = self._create_employee()
        ctr = self._create_contract(emp, wage=6000.00, date_start=date(2024, 10, 1))
        # Aquisitivo 01/10/2024..30/09/2025 -> fim do concessivo em 30/09/2026
        alloc = self._allocation(
            emp, date_from=date(2024, 10, 1), date_to=date(2025, 9, 30)
        )
        slip_set = self._slip(
            emp, ctr, alloc, date(2026, 9, 17), date(2026, 9, 30), 14, 7.0
        )
        slip_out = self._slip(
            emp, ctr, alloc, date(2026, 10, 1), date(2026, 10, 6), 6, 3.0
        )
        slip_set.compute_sheet()
        slip_out.compute_sheet()

        self.assertEqual(slip_set.l10n_br_dias_ferias_dobro, 0)
        self.assertEqual(slip_set.l10n_br_dias_abono_dobro, 0.0)
        self.assertEqual(slip_out.l10n_br_dias_ferias_dobro, 6)
        self.assertEqual(slip_out.l10n_br_dias_abono_dobro, 0.0)
        self.assertAlmostEqualMoney(self._get_line_total(slip_out, "ABONO_DOBRO"), 0.0)
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_out, "ADICIONAL_ABONO_DOBRO"), 0.0
        )
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_out, "FERIAS_DOBRO"), 1200.00
        )
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_out, "ADICIONAL_FERIAS_DOBRO"), 400.00
        )
        # Pseudorregistro em edição (new(..., origin=slip_out)) não duplica o
        # registro gravado nem perde o início do bloco em setembro.
        edicao = self.env["hr.payslip"].new(
            {"l10n_br_dias_abono": 2.75}, origin=slip_out
        )
        self.assertEqual(edicao._l10n_br_inicio_bloco_gozo(), date(2026, 9, 17))
        self.assertEqual(edicao.l10n_br_dias_abono_dobro, 0.0)

    def test_consistencia_dobra_abono_recibo_confirmado_e_rascunho(self):
        """Lançamento retroativo, cancelamento ou exclusão de recibo irmão não
        pode deixar recibo já confirmado com dobra de abono inconsistente."""
        emp = self._create_employee()
        ctr = self._create_contract(emp, wage=6000.00, date_start=date(2024, 10, 1))
        alloc = self._allocation(
            emp, date_from=date(2024, 10, 1), date_to=date(2025, 9, 30)
        )

        # 1) Outubro em verificação (ABONO_DOBRO=600.00): ao criar setembro
        # retroativamente, outubro é recalculado automaticamente para 0.0.
        slip_out = self._slip(
            emp, ctr, alloc, date(2026, 10, 1), date(2026, 10, 6), 6, 3.0
        )
        slip_out.compute_sheet()
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_out, "ABONO_DOBRO"), 600.00
        )
        slip_set_rasc = self._slip(
            emp, ctr, alloc, date(2026, 9, 17), date(2026, 9, 30), 14, 7.0
        )
        self.assertAlmostEqualMoney(self._get_line_total(slip_out, "ABONO_DOBRO"), 0.0)
        # Limpa setembro (outubro ainda em verify: volta a ter ABONO_DOBRO=600)
        slip_set_rasc.unlink()
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_out, "ABONO_DOBRO"), 600.00
        )

        # 2) Confirmar outubro primeiro e tentar criar setembro retroativamente -> bloqueia.
        slip_out.action_payslip_done()
        with self.assertRaises(ValidationError):
            self._slip(emp, ctr, alloc, date(2026, 9, 17), date(2026, 9, 30), 14, 7.0)

        # 3) Voltando outubro para rascunho (e cancelando ou mantendo em rascunho),
        # permite lançar setembro, recalcular e confirmar ambos com consistência.
        slip_out.action_payslip_draft()
        slip_out.action_payslip_cancel()
        slip_set = self._slip(
            emp, ctr, alloc, date(2026, 9, 17), date(2026, 9, 30), 14, 7.0
        )
        slip_out.action_payslip_draft()
        slip_out.compute_sheet()
        self.assertAlmostEqualMoney(self._get_line_total(slip_out, "ABONO_DOBRO"), 0.0)
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_out, "FERIAS_DOBRO"), 1200.00
        )
        slip_out.action_payslip_done()

        # 4) Com outubro confirmado (ABONO_DOBRO=0) e setembro em rascunho,
        # tentar cancelar ou excluir setembro -> bloqueia para manter consistência.
        with self.assertRaises(ValidationError):
            slip_set.action_payslip_cancel()
        with self.assertRaises(ValidationError):
            slip_set.unlink()
        slip_set.compute_sheet()
        slip_set.action_payslip_done()
        self.assertEqual(slip_out.l10n_br_dias_abono_dobro, 0.0)
        self.assertAlmostEqualMoney(self._get_line_total(slip_out, "ABONO_DOBRO"), 0.0)

    def test_refund_sheet_protege_confirmado_e_recalcula_verificacao(self):
        """Devolução (refund_sheet) em setembro com outubro confirmado bloqueia
        com ValidationError; com outubro em verificação, recalcula a dobra."""
        emp = self._create_employee()
        ctr = self._create_contract(emp, wage=6000.00, date_start=date(2024, 10, 1))
        alloc = self._allocation(
            emp, date_from=date(2024, 10, 1), date_to=date(2025, 9, 30)
        )
        slip_set = self._slip(
            emp, ctr, alloc, date(2026, 9, 17), date(2026, 9, 30), 14, 7.0
        )
        slip_out = self._slip(
            emp, ctr, alloc, date(2026, 10, 1), date(2026, 10, 6), 6, 3.0
        )
        slip_set.compute_sheet()
        slip_out.compute_sheet()
        slip_set.action_payslip_done()
        slip_out.action_payslip_done()

        # Com outubro confirmado (done), refund_sheet() em setembro deve bloquear
        with self.assertRaises(ValidationError):
            slip_set.refund_sheet()

        # Voltando outubro para rascunho/verificação, refund_sheet() em setembro
        # passa e recalcula outubro automaticamente para dobrar o abono.
        slip_out.action_payslip_draft()
        slip_out.compute_sheet()
        self.assertAlmostEqualMoney(self._get_line_total(slip_out, "ABONO_DOBRO"), 0.0)
        slip_set.refund_sheet()
        self.assertTrue(slip_set.l10n_br_fora_de_vigor)
        self.assertAlmostEqual(slip_out.l10n_br_dias_abono_dobro, 3.0, places=4)
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_out, "ABONO_DOBRO"), 600.00
        )
        self.assertAlmostEqualMoney(
            self._get_line_total(slip_out, "ADICIONAL_ABONO_DOBRO"), 200.00
        )

    def test_write_datas_abrindo_lacuna_bloqueado_por_fracionamento(self):
        """Alterar apenas date_from/date_to via write() abrindo lacuna de 1 dia
        separa em dois blocos (17 e 3 dias) e dispara ValidationError."""
        emp = self._create_employee()
        ctr = self._create_contract(emp, wage=6000.00, date_start=date(2024, 1, 1))
        alloc = self._allocation(emp)
        self._slip(emp, ctr, alloc, date(2026, 9, 14), date(2026, 9, 30), 17, 8.5)
        slip_out = self._slip(
            emp, ctr, alloc, date(2026, 10, 1), date(2026, 10, 3), 3, 1.5
        )
        with self.assertRaises(ValidationError):
            slip_out.write(
                {"date_from": date(2026, 10, 2), "date_to": date(2026, 10, 4)}
            )

    def test_dizima_periodica_sem_falso_positivo_nem_residuo(self):
        """Soma de frações cuja soma em IEEE 754 supera 10 por 1e-15 (10*10/19 +
        10*6/19 + 10*3/19 == 10.000000000000002) é aceita sem falso positivo;
        período quitado (20 gozados + 10 abono) não deixa resíduo na rescisão."""
        emp = self._create_employee()
        contract = self._create_contract(emp, wage=3000.00, date_start=date(2024, 1, 1))
        alloc = self._allocation(emp)
        a1 = 10.0 * 10 / 19
        a2 = 10.0 * 6 / 19
        a3 = 10.0 * 3 / 19
        self.assertGreater(a1 + a2 + a3, 10.0)
        p1 = self._slip(
            emp, contract, alloc, date(2026, 2, 1), date(2026, 2, 10), 10, a1
        )
        p2 = self._slip(
            emp, contract, alloc, date(2026, 2, 11), date(2026, 2, 16), 6, a2
        )
        p3 = self._slip(
            emp, contract, alloc, date(2026, 2, 17), date(2026, 2, 19), 3, a3
        )
        (p1 | p2 | p3).compute_sheet()
        self.assertAlmostEqualMoney(
            self._get_line_total(p1, "ABONO_PECUNIARIO")
            + self._get_line_total(p2, "ABONO_PECUNIARIO")
            + self._get_line_total(p3, "ABONO_PECUNIARIO"),
            1000.00,
        )

        # Período quitado com dízima (20 gozados + 10 abono = 30): sem resíduo
        emp2 = self._create_employee()
        ctr2 = self._create_contract(emp2, wage=3000.00, date_start=date(2024, 1, 1))
        alloc2 = self._allocation(emp2)
        q1 = self._slip(
            emp2, ctr2, alloc2, date(2026, 2, 15), date(2026, 2, 28), 14, 10.0 * 2 / 3
        )
        q2 = self._slip(
            emp2, ctr2, alloc2, date(2026, 3, 1), date(2026, 3, 6), 6, 10.0 * 1 / 3
        )
        (q1 | q2).compute_sheet()
        (q1 | q2).write({"state": "done"})
        rescisao = self.env["hr.payslip"].create(
            {
                "name": "Rescisão",
                "employee_id": emp2.id,
                "contract_id": ctr2.id,
                "struct_id": self.structure_rescisao.id,
                "date_from": date(2026, 4, 1),
                "date_to": date(2026, 4, 15),
                "company_id": self.env.company.id,
            }
        )
        self.assertEqual(rescisao._l10n_br_ferias_vencidas_dados(), [])

    def test_validacoes_limites_abono_fracionado(self):
        """Validações de não finito, negativo, > 1/3, soma > 1/3, gozo+abono > direito
        e mensagem de excesso de ausência com saldo fracionado."""
        emp = self._create_employee()
        contract = self._create_contract(emp, wage=3000.00, date_start=date(2024, 1, 1))
        alloc30 = self._allocation(emp, faltas=0)

        # Não finitos (NaN, +inf, -inf)
        for invalido in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValidationError):
                self._slip(
                    emp,
                    contract,
                    alloc30,
                    date(2026, 2, 1),
                    date(2026, 2, 15),
                    15,
                    invalido,
                )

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

        # Saldo fracionado (30 - 8,5 = 21,5): ausência de 22 dias mostra 21,5 e 0,5
        emp3 = self._create_employee()
        contract3 = self._create_contract(
            emp3, wage=3000.00, date_start=date(2024, 1, 1)
        )
        alloc3 = self._allocation(emp3)
        self._slip(
            emp3, contract3, alloc3, date(2026, 9, 14), date(2026, 9, 30), 17, 8.5
        )
        with self.assertRaisesRegex(ValidationError, r"21,5.*0,5"):
            self.env["hr.leave"].create(
                {
                    "employee_id": emp3.id,
                    "holiday_status_id": self.leave_type_ferias.id,
                    "request_date_from": date(2026, 9, 14),
                    "request_date_to": date(2026, 10, 5),  # 22 dias corridos
                }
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
