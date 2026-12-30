import datetime as dt_module
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from decimal import Decimal
from datetime import date, timedelta
from unittest.mock import patch
from .models import (
    SimulationConfig,
    MonthlyPlan,
    CreditEstimate,
    CreditDefault,
    DefaultChargeOverride,
    MonthlyPlanDefault,
)
from .views import (
    get_card_plan,
    calculate_closing_date,
    calculate_billing_month,
    calculate_billing_month_for_purchase,
    is_odd_month,
    get_active_defaults_ordered,
    get_active_card_defaults,
    get_card_by_key,
    get_cards_by_closing_day,
    get_active_config,
    _advance_year_month,
    _build_plan_transactions,
    _build_plan_timeline,
    DefaultEntry,
    _build_estimate_summary,
    _collect_default_candidates,
    _inject_default_entries_to_summary,
    _sort_and_split_summary,
    get_credit_estimate_period,
)
from budget_app.utils.date_utils import parse_year_month


class HelperFunctionTests(TestCase):
    """ヘルパー関数のテスト"""

    def setUp(self):
        """テスト用のデータを作成"""
        # カード設定を作成
        self.card1 = MonthlyPlanDefault(
            title='楽天カード',
            card_id='card_1',
            is_active=True,
            closing_day=5,
            is_end_of_month=False,
            withdrawal_day=27,
            order=1
        )
        self.card1.save()
        # save()後にkeyを手動設定
        MonthlyPlanDefault.objects.filter(pk=self.card1.pk).update(key='card_1')
        self.card1.refresh_from_db()

        self.card2 = MonthlyPlanDefault(
            title='三井住友カード',
            card_id='card_2',
            is_active=True,
            closing_day=None,
            is_end_of_month=True,
            withdrawal_day=10,
            order=2
        )
        self.card2.save()
        MonthlyPlanDefault.objects.filter(pk=self.card2.pk).update(key='card_2')
        self.card2.refresh_from_db()

        self.inactive_card = MonthlyPlanDefault(
            title='無効なカード',
            card_id='card_3',
            is_active=False,
            closing_day=15,
            order=3
        )
        self.inactive_card.save()
        MonthlyPlanDefault.objects.filter(pk=self.inactive_card.pk).update(key='card_3')
        self.inactive_card.refresh_from_db()

    def test_get_card_plan(self):
        """get_card_plan関数のテスト"""
        # 有効なカードを取得
        card = get_card_plan('card_1')
        self.assertIsNotNone(card)
        self.assertEqual(card.title, '楽天カード')

        # 無効なカードは取得されない
        card = get_card_plan('card_3')
        self.assertIsNone(card)

    def test_calculate_closing_date(self):
        """calculate_closing_date関数のテスト"""
        # 指定日締め（5日締め）: year_month+1の5日
        closing = calculate_closing_date('2025-01', 'card_1')
        self.assertEqual(closing, date(2025, 2, 5))

        # 月末締め: year_monthの月末
        closing = calculate_closing_date('2025-02', 'card_2')
        self.assertEqual(closing, date(2025, 2, 28))

    def test_calculate_billing_month(self):
        """calculate_billing_month関数のテスト"""
        # 指定日締め（is_end_of_month=False）: +2ヶ月
        billing = calculate_billing_month('2025-01', 'card_1')
        self.assertEqual(billing, '2025-03')

        # 月末締め（is_end_of_month=True）: +1ヶ月
        billing = calculate_billing_month('2025-01', 'card_2')
        self.assertEqual(billing, '2025-02')

    def test_is_odd_month(self):
        """is_odd_month関数のテスト"""
        self.assertTrue(is_odd_month('2025-01'))
        self.assertFalse(is_odd_month('2025-02'))
        self.assertTrue(is_odd_month('2025-03'))

    def test_get_active_defaults_ordered(self):
        """get_active_defaults_ordered関数のテスト"""
        defaults = get_active_defaults_ordered()
        self.assertEqual(defaults.count(), 2)

    def test_get_active_card_defaults(self):
        """get_active_card_defaults関数のテスト"""
        cards = get_active_card_defaults()
        self.assertEqual(cards.count(), 2)

    def test_get_card_by_key(self):
        """get_card_by_key関数のテスト"""
        card = get_card_by_key('card_1')
        self.assertIsNotNone(card)
        self.assertEqual(card.title, '楽天カード')

    def test_get_cards_by_closing_day(self):
        """get_cards_by_closing_day関数のテスト"""
        cards = get_cards_by_closing_day(5)
        self.assertEqual(cards.count(), 1)


class MonthlyPlanModelTests(TestCase):
    """MonthlyPlanモデルのテスト"""

    def setUp(self):
        """テスト用のデータを作成"""
        self.plan = MonthlyPlan.objects.create(
            year_month='2025-01',
            gross_salary=300000,
            deductions=60000,
            transportation=10000,
            items={
                'rent': 80000,
                'utilities': 15000,
                'food': 30000,
            }
        )

    def test_get_item(self):
        """get_itemメソッドのテスト"""
        self.assertEqual(self.plan.get_item('rent'), 80000)
        self.assertEqual(self.plan.get_item('utilities'), 15000)
        self.assertEqual(self.plan.get_item('nonexistent'), 0)

    def test_get_total_income(self):
        """get_total_incomeメソッドのテスト"""
        # get_total_income()はMonthlyPlanDefaultのpayment_type='deposit'項目を探す
        # テストデータにはそのような項目がないため0が返る（正常）
        total = self.plan.get_total_income()
        self.assertEqual(total, 0)

    def test_str(self):
        """__str__メソッドのテスト"""
        self.assertEqual(str(self.plan), '2025-01')


class CreditEstimateModelTests(TestCase):
    """CreditEstimateモデルのテスト"""

    def setUp(self):
        """テスト用のデータを作成"""
        self.card = MonthlyPlanDefault(
            title='テストカード',
            card_id='test_card',
            is_active=True,
            order=1
        )
        self.card.save()
        MonthlyPlanDefault.objects.filter(pk=self.card.pk).update(key='test_card')

    def test_create_credit_estimate(self):
        """CreditEstimateの作成テスト"""
        estimate = CreditEstimate.objects.create(
            card_type='test_card',
            description='テスト購入',
            amount=10000,
            billing_month='2025-02'
        )
        self.assertEqual(estimate.description, 'テスト購入')
        self.assertEqual(estimate.amount, 10000)


class MonthlyPlanDefaultModelTests(TestCase):
    """MonthlyPlanDefaultモデルのテスト"""

    def test_create_default_item(self):
        """デフォルト項目の作成テスト"""
        item = MonthlyPlanDefault(
            title='家賃',
            amount=80000,
            is_active=True,
            order=1
        )
        item.save()
        self.assertEqual(item.title, '家賃')
        self.assertEqual(item.amount, 80000)

    def test_is_credit_card(self):
        """is_credit_cardメソッドのテスト"""
        # is_credit_card()はclosing_dayまたはis_end_of_monthが設定されているかで判定
        card = MonthlyPlanDefault(
            title='楽天カード',
            card_id='card_1',
            is_active=True,
            closing_day=5,  # これが設定されているのでTrue
            order=1
        )
        card.save()
        self.assertTrue(card.is_credit_card())

        item = MonthlyPlanDefault(
            title='家賃',
            is_active=True,
            order=2
            # closing_dayもis_end_of_monthも設定されていないのでFalse
        )
        item.save()
        self.assertFalse(item.is_credit_card())


class CreditCardLogicTests(TestCase):
    """クレジットカード処理の詳細テスト"""

    def setUp(self):
        """テスト用のカード設定を作成"""
        # 5日締め翌々月27日払いカード（楽天カード想定）
        self.rakuten_card = MonthlyPlanDefault(
            title='楽天カード',
            card_id='rakuten',
            is_active=True,
            closing_day=5,
            is_end_of_month=False,
            withdrawal_day=27,
            order=1
        )
        self.rakuten_card.save()
        MonthlyPlanDefault.objects.filter(pk=self.rakuten_card.pk).update(key='rakuten')
        self.rakuten_card.refresh_from_db()

        # 月末締め翌月10日払いカード（三井住友カード想定）
        self.smbc_card = MonthlyPlanDefault(
            title='三井住友カード',
            card_id='smbc',
            is_active=True,
            closing_day=None,
            is_end_of_month=True,
            withdrawal_day=10,
            order=2
        )
        self.smbc_card.save()
        MonthlyPlanDefault.objects.filter(pk=self.smbc_card.pk).update(key='smbc')
        self.smbc_card.refresh_from_db()

        # 15日締め翌月10日払いカード（VIEWカード想定）
        self.view_card = MonthlyPlanDefault(
            title='VIEWカード',
            card_id='view',
            is_active=True,
            closing_day=15,
            is_end_of_month=False,
            withdrawal_day=4,
            order=3
        )
        self.view_card.save()
        MonthlyPlanDefault.objects.filter(pk=self.view_card.pk).update(key='view')
        self.view_card.refresh_from_db()

    def test_closing_date_calculation_various_cards(self):
        """様々なカードの締め日計算テスト"""
        # 楽天カード（5日締め）: 2025-01 → 2025-02-05
        closing = calculate_closing_date('2025-01', 'rakuten')
        self.assertEqual(closing, date(2025, 2, 5))

        # 三井住友カード（月末締め）: 2025-01 → 2025-01-31
        closing = calculate_closing_date('2025-01', 'smbc')
        self.assertEqual(closing, date(2025, 1, 31))

        # VIEWカード（15日締め）: 2025-01 → 2025-02-15
        closing = calculate_closing_date('2025-01', 'view')
        self.assertEqual(closing, date(2025, 2, 15))

        # 2月の月末締め: 2025-02 → 2025-02-28
        closing = calculate_closing_date('2025-02', 'smbc')
        self.assertEqual(closing, date(2025, 2, 28))

    def test_billing_month_calculation_various_cards(self):
        """様々なカードの引き落とし月計算テスト"""
        # 楽天カード（指定日締め）: 利用月+2ヶ月
        billing = calculate_billing_month('2025-01', 'rakuten')
        self.assertEqual(billing, '2025-03')

        billing = calculate_billing_month('2025-11', 'rakuten')
        self.assertEqual(billing, '2026-01')  # 年をまたぐケース

        # 三井住友カード（月末締め）: 利用月+1ヶ月
        billing = calculate_billing_month('2025-01', 'smbc')
        self.assertEqual(billing, '2025-02')

        billing = calculate_billing_month('2025-12', 'smbc')
        self.assertEqual(billing, '2026-01')  # 年をまたぐケース

        # VIEWカード（15日締め）: 利用月+2ヶ月
        billing = calculate_billing_month('2025-01', 'view')
        self.assertEqual(billing, '2025-03')

    def test_split_payment_billing_month(self):
        """分割払いの引き落とし月計算テスト"""
        # 楽天カード 2回払い
        # 1回目: 2025-01 → 2025-03
        billing_1st = calculate_billing_month('2025-01', 'rakuten', split_part=1)
        self.assertEqual(billing_1st, '2025-03')

        # 2回目: 2025-01 → 2025-04
        billing_2nd = calculate_billing_month('2025-01', 'rakuten', split_part=2)
        self.assertEqual(billing_2nd, '2025-04')

        # 年をまたぐケース
        billing_1st = calculate_billing_month('2025-11', 'rakuten', split_part=1)
        self.assertEqual(billing_1st, '2026-01')

        billing_2nd = calculate_billing_month('2025-11', 'rakuten', split_part=2)
        self.assertEqual(billing_2nd, '2026-02')

    def test_year_boundary_cases(self):
        """年またぎのエッジケーステスト"""
        # 12月の処理
        closing = calculate_closing_date('2025-12', 'rakuten')
        self.assertEqual(closing, date(2026, 1, 5))

        billing = calculate_billing_month('2025-12', 'rakuten')
        self.assertEqual(billing, '2026-02')

        # 11月から年をまたぐケース
        billing = calculate_billing_month('2025-11', 'rakuten')
        self.assertEqual(billing, '2026-01')

    def test_credit_estimate_creation(self):
        """クレジット見積もりの作成テスト"""
        estimate = CreditEstimate.objects.create(
            card_type='rakuten',
            description='テスト購入',
            amount=10000,
            billing_month='2025-03',
            is_split_payment=False,
            is_bonus_payment=False
        )
        self.assertEqual(estimate.card_type, 'rakuten')
        self.assertEqual(estimate.amount, 10000)
        self.assertFalse(estimate.is_split_payment)
        self.assertFalse(estimate.is_bonus_payment)

    def test_split_payment_estimate(self):
        """分割払い見積もりのテスト"""
        # 2回払いの見積もり（1回目）
        estimate1 = CreditEstimate.objects.create(
            card_type='rakuten',
            description='高額商品',
            amount=20000,  # 1回あたりの金額
            billing_month='2025-03',
            is_split_payment=True,
            split_payment_part=1,
            split_payment_group='test_group_1'
        )
        self.assertTrue(estimate1.is_split_payment)
        self.assertEqual(estimate1.split_payment_part, 1)
        self.assertEqual(estimate1.split_payment_group, 'test_group_1')

        # 2回払いの見積もり（2回目）
        estimate2 = CreditEstimate.objects.create(
            card_type='rakuten',
            description='高額商品',
            amount=20000,
            billing_month='2025-04',
            is_split_payment=True,
            split_payment_part=2,
            split_payment_group='test_group_1'
        )
        self.assertEqual(estimate2.split_payment_part, 2)
        self.assertEqual(estimate2.split_payment_group, 'test_group_1')

    def test_bonus_payment_estimate(self):
        """ボーナス払い見積もりのテスト"""
        estimate = CreditEstimate.objects.create(
            card_type='rakuten',
            description='ボーナス一括',
            amount=50000,
            billing_month='2025-07',  # 夏のボーナス月
            is_bonus_payment=True
        )
        self.assertTrue(estimate.is_bonus_payment)

    def test_usd_payment_estimate(self):
        """ドル建て決済のテスト"""
        estimate = CreditEstimate.objects.create(
            card_type='rakuten',
            description='海外通販',
            amount=15000,  # 円換算後
            billing_month='2025-03',
            is_usd=True,
            usd_amount=Decimal('100.00')
        )
        self.assertTrue(estimate.is_usd)
        self.assertEqual(estimate.usd_amount, Decimal('100.00'))
        # 円換算された金額も保存される
        self.assertEqual(estimate.amount, 15000)


@override_settings(STATICFILES_STORAGE='django.contrib.staticfiles.storage.StaticFilesStorage')
class ViewTests(TestCase):
    """ビューのテスト"""

    def setUp(self):
        """テスト用のクライアントとデータを作成"""
        self.client = Client()
        self.config = SimulationConfig.objects.create(
            initial_balance=1000000,
            is_active=True,
            start_date=date.today(),
            simulation_months=12
        )
        self.plan = MonthlyPlan.objects.create(
            year_month='2025-02',
            gross_salary=300000,
            deductions=60000,
            transportation=10000
        )

    def test_plan_list_view(self):
        """月次計画一覧ビューのテスト"""
        response = self.client.get(reverse('budget_app:plan_list'))
        self.assertEqual(response.status_code, 200)

    def test_config_view_get(self):
        """設定ビュー（GET）のテスト"""
        response = self.client.get(reverse('budget_app:config'))
        self.assertEqual(response.status_code, 200)

    def test_plan_data_view(self):
        """月次計画データビューのテスト"""
        response = self.client.get(reverse('budget_app:plan_data', args=[self.plan.pk]))
        self.assertEqual(response.status_code, 200)


class BillingMonthForPurchaseTests(TestCase):
    """purchase_dateベースのbilling_month計算テスト（カード変更対応）"""

    def setUp(self):
        """テスト用カード設定"""
        # VIEWカード: 5日締め、翌々月4日払い
        self.view_card = MonthlyPlanDefault(
            title='VIEWカード',
            card_id='view_card',
            is_active=True,
            closing_day=5,
            is_end_of_month=False,
            withdrawal_day=4,
            order=1
        )
        self.view_card.save()
        MonthlyPlanDefault.objects.filter(pk=self.view_card.pk).update(key='view_card')
        self.view_card.refresh_from_db()

        # 楽天カード: 月末締め、翌月27日払い
        self.rakuten_card = MonthlyPlanDefault(
            title='楽天カード',
            card_id='rakuten_card',
            is_active=True,
            closing_day=None,
            is_end_of_month=True,
            withdrawal_day=27,
            order=2
        )
        self.rakuten_card.save()
        MonthlyPlanDefault.objects.filter(pk=self.rakuten_card.pk).update(key='rakuten_card')
        self.rakuten_card.refresh_from_db()

        # VERMILLIONカード: 10日締め、翌月10日払い
        self.vermillion_card = MonthlyPlanDefault(
            title='VERMILLION CARD',
            card_id='vermillion_card',
            is_active=True,
            closing_day=10,
            is_end_of_month=False,
            withdrawal_day=10,
            order=3
        )
        self.vermillion_card.save()
        MonthlyPlanDefault.objects.filter(pk=self.vermillion_card.pk).update(key='vermillion_card')
        self.vermillion_card.refresh_from_db()

        # PayPayカード: 月末締め、翌月27日払い
        self.paypay_card = MonthlyPlanDefault(
            title='PayPayカード',
            card_id='paypay_card',
            is_active=True,
            closing_day=None,
            is_end_of_month=True,
            withdrawal_day=27,
            order=4
        )
        self.paypay_card.save()
        MonthlyPlanDefault.objects.filter(pk=self.paypay_card.pk).update(key='paypay_card')
        self.paypay_card.refresh_from_db()

    # ========================================
    # VIEWカード（5日締め）の基本テスト
    # ========================================
    def test_view_card_payment_day_before_closing(self):
        """VIEW(5日締め): 利用日4日 ≤ 締め日5日 → 翌月払い"""
        # 1/4利用 → 1/5締めに入る → 2月払い
        self.assertEqual(
            calculate_billing_month_for_purchase(4, '2026-01', 'view_card'),
            '2026-02'
        )
        # 3/4利用 → 3/5締めに入る → 4月払い
        self.assertEqual(
            calculate_billing_month_for_purchase(4, '2026-03', 'view_card'),
            '2026-04'
        )

    def test_view_card_payment_day_on_closing(self):
        """VIEW(5日締め): 利用日5日 = 締め日5日 → 翌月払い"""
        # 1/5利用 → 1/5締めに入る → 2月払い
        self.assertEqual(
            calculate_billing_month_for_purchase(5, '2026-01', 'view_card'),
            '2026-02'
        )

    def test_view_card_payment_day_after_closing(self):
        """VIEW(5日締め): 利用日10日 > 締め日5日 → 翌々月払い"""
        # 1/10利用 → 2/5締めに入る → 3月払い
        self.assertEqual(
            calculate_billing_month_for_purchase(10, '2026-01', 'view_card'),
            '2026-03'
        )
        # 1/24利用 → 2/5締めに入る → 3月払い
        self.assertEqual(
            calculate_billing_month_for_purchase(24, '2026-01', 'view_card'),
            '2026-03'
        )

    # ========================================
    # 楽天カード（月末締め）の基本テスト
    # ========================================
    def test_rakuten_card_any_payment_day(self):
        """楽天(月末締め): どの利用日でも当月末締め → 翌月払い"""
        # 1/4利用 → 1/31締め → 2月払い
        self.assertEqual(
            calculate_billing_month_for_purchase(4, '2026-01', 'rakuten_card'),
            '2026-02'
        )
        # 1/15利用 → 1/31締め → 2月払い
        self.assertEqual(
            calculate_billing_month_for_purchase(15, '2026-01', 'rakuten_card'),
            '2026-02'
        )
        # 1/28利用 → 1/31締め → 2月払い
        self.assertEqual(
            calculate_billing_month_for_purchase(28, '2026-01', 'rakuten_card'),
            '2026-02'
        )

    # ========================================
    # VERMILLIONカード（10日締め）の基本テスト
    # ========================================
    def test_vermillion_card_before_closing(self):
        """VERMILLION(10日締め): 利用日4日 ≤ 10日 → 翌月払い"""
        self.assertEqual(
            calculate_billing_month_for_purchase(4, '2026-01', 'vermillion_card'),
            '2026-02'
        )

    def test_vermillion_card_on_closing(self):
        """VERMILLION(10日締め): 利用日10日 = 10日 → 翌月払い"""
        self.assertEqual(
            calculate_billing_month_for_purchase(10, '2026-01', 'vermillion_card'),
            '2026-02'
        )

    def test_vermillion_card_after_closing(self):
        """VERMILLION(10日締め): 利用日15日 > 10日 → 翌々月払い"""
        self.assertEqual(
            calculate_billing_month_for_purchase(15, '2026-01', 'vermillion_card'),
            '2026-03'
        )

    # ========================================
    # カード変更時のテスト（メイン修正対象）
    # ========================================
    def test_card_change_view_to_rakuten_payment_day_4(self):
        """VIEW→楽天 (payment_day=4): 3/4利用 → 楽天3月末締め → 4月払い"""
        # VIEWのまま: 3/4利用 → 3/5締め → 4月払い(4/4)
        self.assertEqual(
            calculate_billing_month_for_purchase(4, '2026-03', 'view_card'),
            '2026-04'
        )
        # 楽天に変更: 3/4利用 → 3/31締め → 4月払い(4/27)
        self.assertEqual(
            calculate_billing_month_for_purchase(4, '2026-03', 'rakuten_card'),
            '2026-04'
        )

    def test_card_change_view_to_rakuten_payment_day_24(self):
        """VIEW→楽天 (payment_day=24): 支払月が変わるケース"""
        # VIEWのまま: 1/24利用 → 24>5 → 翌々月 → 3月払い(3/4)
        self.assertEqual(
            calculate_billing_month_for_purchase(24, '2026-01', 'view_card'),
            '2026-03'
        )
        # 楽天に変更: 1/24利用 → 1/31締め → 2月払い(2/27)
        self.assertEqual(
            calculate_billing_month_for_purchase(24, '2026-01', 'rakuten_card'),
            '2026-02'
        )

    def test_card_change_rakuten_to_view_payment_day_4(self):
        """楽天→VIEW (payment_day=4)"""
        # 楽天: 3/4利用 → 3月末締め → 4月払い
        self.assertEqual(
            calculate_billing_month_for_purchase(4, '2026-03', 'rakuten_card'),
            '2026-04'
        )
        # VIEWに変更: 3/4利用 → 3/5締め → 4月払い
        self.assertEqual(
            calculate_billing_month_for_purchase(4, '2026-03', 'view_card'),
            '2026-04'
        )

    def test_card_change_rakuten_to_view_payment_day_10(self):
        """楽天→VIEW (payment_day=10): 支払月が変わるケース"""
        # 楽天: 3/10利用 → 3月末締め → 4月払い
        self.assertEqual(
            calculate_billing_month_for_purchase(10, '2026-03', 'rakuten_card'),
            '2026-04'
        )
        # VIEWに変更: 3/10利用 → 10>5 → 翌々月 → 5月払い
        self.assertEqual(
            calculate_billing_month_for_purchase(10, '2026-03', 'view_card'),
            '2026-05'
        )

    def test_card_change_view_to_vermillion_payment_day_4(self):
        """VIEW→VERMILLION (payment_day=4): 両方締め日前 → 同じ月"""
        # VIEW: 1/4 ≤ 5 → 2月
        self.assertEqual(
            calculate_billing_month_for_purchase(4, '2026-01', 'view_card'),
            '2026-02'
        )
        # VERMILLION: 1/4 ≤ 10 → 2月
        self.assertEqual(
            calculate_billing_month_for_purchase(4, '2026-01', 'vermillion_card'),
            '2026-02'
        )

    def test_card_change_view_to_vermillion_payment_day_7(self):
        """VIEW→VERMILLION (payment_day=7): VIEWは翌々月、VERMILLIONは翌月"""
        # VIEW: 1/7 > 5 → 3月
        self.assertEqual(
            calculate_billing_month_for_purchase(7, '2026-01', 'view_card'),
            '2026-03'
        )
        # VERMILLION: 1/7 ≤ 10 → 2月
        self.assertEqual(
            calculate_billing_month_for_purchase(7, '2026-01', 'vermillion_card'),
            '2026-02'
        )

    # ========================================
    # 年またぎテスト
    # ========================================
    def test_year_boundary_view_card(self):
        """VIEW(5日締め) 年またぎ: 11月・12月利用"""
        # 11/10利用 → 10>5 → 翌々月 → 1月(翌年)
        self.assertEqual(
            calculate_billing_month_for_purchase(10, '2025-11', 'view_card'),
            '2026-01'
        )
        # 12/4利用 → 4≤5 → 翌月 → 1月(翌年)
        self.assertEqual(
            calculate_billing_month_for_purchase(4, '2025-12', 'view_card'),
            '2026-01'
        )
        # 12/10利用 → 10>5 → 翌々月 → 2月(翌年)
        self.assertEqual(
            calculate_billing_month_for_purchase(10, '2025-12', 'view_card'),
            '2026-02'
        )

    def test_year_boundary_rakuten_card(self):
        """楽天(月末締め) 年またぎ: 12月利用 → 1月払い"""
        self.assertEqual(
            calculate_billing_month_for_purchase(15, '2025-12', 'rakuten_card'),
            '2026-01'
        )

    # ========================================
    # 2月（短い月）のエッジケース
    # ========================================
    def test_february_payment_day_29(self):
        """2月にpayment_day=29の場合、28日にクランプ"""
        # 2026年は平年なので2/28が最大
        # VIEW: 28>5 → 翌々月 → 4月
        self.assertEqual(
            calculate_billing_month_for_purchase(29, '2026-02', 'view_card'),
            '2026-04'
        )
        # 楽天: 月末締め → 3月
        self.assertEqual(
            calculate_billing_month_for_purchase(29, '2026-02', 'rakuten_card'),
            '2026-03'
        )

    def test_february_leap_year(self):
        """うるう年の2月: payment_day=29 → 29日のまま"""
        # 2028年はうるう年
        # VIEW: 29>5 → 翌々月 → 4月
        self.assertEqual(
            calculate_billing_month_for_purchase(29, '2028-02', 'view_card'),
            '2028-04'
        )

    def test_payment_day_31_in_short_month(self):
        """payment_day=31の場合、30日の月でクランプ"""
        # 4月(30日まで): payment_day=31 → 30日
        # VIEW: 30>5 → 翌々月 → 6月
        self.assertEqual(
            calculate_billing_month_for_purchase(31, '2026-04', 'view_card'),
            '2026-06'
        )


class DefaultChargeUpdateScopeTests(TestCase):
    """定期デフォルト変更時の適用範囲テスト（利用日ベース）"""

    def setUp(self):
        """テスト用カードと定期デフォルトを作成"""
        self.view_card = MonthlyPlanDefault(
            title='VIEWカード',
            card_id='view_card',
            is_active=True,
            closing_day=5,
            is_end_of_month=False,
            withdrawal_day=4,
            order=1
        )
        self.view_card.save()
        MonthlyPlanDefault.objects.filter(pk=self.view_card.pk).update(key='view_card')

        self.rakuten_card = MonthlyPlanDefault(
            title='楽天カード',
            card_id='rakuten_card',
            is_active=True,
            closing_day=None,
            is_end_of_month=True,
            withdrawal_day=27,
            order=2
        )
        self.rakuten_card.save()
        MonthlyPlanDefault.objects.filter(pk=self.rakuten_card.pk).update(key='rakuten_card')

        # 定期デフォルト: Heroku (payment_day=4, VIEW)
        self.heroku = CreditDefault.objects.create(
            key='heroku_test',
            label='Heroku',
            card_type='view_card',
            amount=1728,
            payment_day=4,
            is_active=True,
        )

        # 各月のoverideを作成
        for ym in ['2026-01', '2026-02', '2026-03', '2026-04', '2026-05']:
            DefaultChargeOverride.objects.create(
                default=self.heroku,
                year_month=ym,
                amount=1728,
                card_type='view_card',
            )

    @patch('budget_app.views.timezone')
    def test_update_only_future_purchase_dates(self, mock_timezone):
        """カード変更は利用日が今日より後のoverrideのみ更新"""
        from django.utils import timezone as real_tz
        import datetime

        # 今日を2026-02-14に固定
        mock_now = real_tz.now()
        fixed_dt = datetime.datetime(2026, 2, 14, 12, 0, 0, tzinfo=datetime.timezone.utc)
        mock_timezone.now.return_value = fixed_dt
        mock_timezone.localtime.return_value = fixed_dt

        client = Client()
        # payment_day=4なので:
        # 2026-01: 1/4 → 過去 → 変更しない
        # 2026-02: 2/4 → 過去 → 変更しない
        # 2026-03: 3/4 → 未来 → 変更する
        # 2026-04: 4/4 → 未来 → 変更する
        # 2026-05: 5/4 → 未来 → 変更する

        response = client.post(
            reverse('budget_app:credit_defaults'),
            {
                'action': 'update',
                'id': self.heroku.pk,
                'label': 'Heroku',
                'card_type': 'rakuten_card',
                'amount': '1728',
                'payment_day': '4',
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )

        self.assertEqual(response.status_code, 200)

        # 過去の利用月は変更されていないことを確認
        ov_01 = DefaultChargeOverride.objects.get(default=self.heroku, year_month='2026-01')
        self.assertEqual(ov_01.card_type, 'view_card', '1/4は過去なので変更しない')

        ov_02 = DefaultChargeOverride.objects.get(default=self.heroku, year_month='2026-02')
        self.assertEqual(ov_02.card_type, 'view_card', '2/4は過去なので変更しない')

        # 未来の利用月は変更されていることを確認
        ov_03 = DefaultChargeOverride.objects.get(default=self.heroku, year_month='2026-03')
        self.assertEqual(ov_03.card_type, 'rakuten_card', '3/4は未来なので変更する')

        ov_04 = DefaultChargeOverride.objects.get(default=self.heroku, year_month='2026-04')
        self.assertEqual(ov_04.card_type, 'rakuten_card', '4/4は未来なので変更する')

        ov_05 = DefaultChargeOverride.objects.get(default=self.heroku, year_month='2026-05')
        self.assertEqual(ov_05.card_type, 'rakuten_card', '5/4は未来なので変更する')

    @patch('budget_app.views.timezone')
    def test_manual_override_not_overwritten(self, mock_timezone):
        """手動で金額変更済みのoverrideは上書きしない"""
        import datetime

        fixed_dt = datetime.datetime(2026, 2, 14, 12, 0, 0, tzinfo=datetime.timezone.utc)
        mock_timezone.now.return_value = fixed_dt
        mock_timezone.localtime.return_value = fixed_dt

        # 2026-04のoverrideを手動で金額変更
        ov_04 = DefaultChargeOverride.objects.get(default=self.heroku, year_month='2026-04')
        ov_04.amount = 999
        ov_04.save()

        client = Client()
        response = client.post(
            reverse('budget_app:credit_defaults'),
            {
                'action': 'update',
                'id': self.heroku.pk,
                'label': 'Heroku',
                'card_type': 'view_card',
                'amount': '2000',  # 1728→2000に変更
                'payment_day': '4',
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )

        self.assertEqual(response.status_code, 200)

        # 手動変更済みの2026-04は金額が変わらない（元の金額1728と異なるため）
        ov_04.refresh_from_db()
        self.assertEqual(ov_04.amount, 999, '手動変更済みは上書きしない')

        # 2026-03は元の金額1728のまま → 2000に更新される
        ov_03 = DefaultChargeOverride.objects.get(default=self.heroku, year_month='2026-03')
        self.assertEqual(ov_03.amount, 2000, '未変更のoverrideは更新する')

    @patch('budget_app.views.timezone')
    def test_payment_day_24_update_scope(self, mock_timezone):
        """payment_day=24の場合: 2/24は未来(2/14基準)なので更新対象"""
        import datetime

        fixed_dt = datetime.datetime(2026, 2, 14, 12, 0, 0, tzinfo=datetime.timezone.utc)
        mock_timezone.now.return_value = fixed_dt
        mock_timezone.localtime.return_value = fixed_dt

        # NTTっぽい定期デフォルト (payment_day=24)
        ntt = CreditDefault.objects.create(
            key='ntt_test',
            label='NTT',
            card_type='view_card',
            amount=5170,
            payment_day=24,
            is_active=True,
        )
        for ym in ['2026-01', '2026-02', '2026-03']:
            DefaultChargeOverride.objects.create(
                default=ntt, year_month=ym, amount=5170, card_type='view_card',
            )

        client = Client()
        response = client.post(
            reverse('budget_app:credit_defaults'),
            {
                'action': 'update',
                'id': ntt.pk,
                'label': 'NTT',
                'card_type': 'rakuten_card',
                'amount': '5170',
                'payment_day': '24',
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )

        self.assertEqual(response.status_code, 200)

        # 1/24は過去 → 変更しない
        ov_01 = DefaultChargeOverride.objects.get(default=ntt, year_month='2026-01')
        self.assertEqual(ov_01.card_type, 'view_card')

        # 2/24は未来（今日は2/14）→ 変更する
        ov_02 = DefaultChargeOverride.objects.get(default=ntt, year_month='2026-02')
        self.assertEqual(ov_02.card_type, 'rakuten_card')

        # 3/24は未来 → 変更する
        ov_03 = DefaultChargeOverride.objects.get(default=ntt, year_month='2026-03')
        self.assertEqual(ov_03.card_type, 'rakuten_card')


class CardChangeBillingSimulationTests(TestCase):
    """カード変更時のbilling_month計算の統合テスト（実際のデータフロー）"""

    def setUp(self):
        """実際のカード設定に近いテストデータ"""
        # VIEW: 5日締め、4日払い
        self.view_card = MonthlyPlanDefault(
            title='VIEWカード', card_id='view_card', is_active=True,
            closing_day=5, is_end_of_month=False, withdrawal_day=4, order=1
        )
        self.view_card.save()
        MonthlyPlanDefault.objects.filter(pk=self.view_card.pk).update(key='view_card')

        # 楽天: 月末締め、27日払い
        self.rakuten_card = MonthlyPlanDefault(
            title='楽天カード', card_id='rakuten_card', is_active=True,
            closing_day=None, is_end_of_month=True, withdrawal_day=27, order=2
        )
        self.rakuten_card.save()
        MonthlyPlanDefault.objects.filter(pk=self.rakuten_card.pk).update(key='rakuten_card')

    def test_heroku_view_to_rakuten_full_simulation(self):
        """Heroku(payment_day=4)をVIEW→楽天に変更した場合のフルシミュレーション

        期待動作:
        - 利用月2026-01(VIEW): 1/4 ≤ 5日 → 2月払い(2/4) [変更前のまま]
        - 利用月2026-02(VIEW): 2/4 ≤ 5日 → 3月払い(3/4) [変更前のまま]
        - 利用月2026-03(楽天): 3/4 → 月末締め → 4月払い(4/27)
        - 利用月2026-04(楽天): 4/4 → 月末締め → 5月払い(5/27)
        """
        test_cases = [
            # (payment_day, year_month, card_type, expected_billing)
            (4, '2026-01', 'view_card', '2026-02'),     # 変更前
            (4, '2026-02', 'view_card', '2026-03'),     # 変更前
            (4, '2026-03', 'rakuten_card', '2026-04'),  # 変更後
            (4, '2026-04', 'rakuten_card', '2026-05'),  # 変更後
            (4, '2026-05', 'rakuten_card', '2026-06'),  # 変更後
        ]

        billing_months = []
        for payment_day, ym, card, expected in test_cases:
            result = calculate_billing_month_for_purchase(payment_day, ym, card)
            self.assertEqual(result, expected,
                f'payment_day={payment_day} ym={ym} card={card}: '
                f'expected={expected} got={result}')
            billing_months.append(result)

        # 重複チェック: 同じbilling_monthに2つ入らない
        self.assertEqual(len(billing_months), len(set(billing_months)),
            f'billing_monthに重複あり: {billing_months}')

    def test_ntt_view_to_rakuten_full_simulation(self):
        """NTT(payment_day=24)をVIEW→楽天に変更した場合

        期待動作:
        - 利用月2026-01(VIEW): 1/24 > 5日 → 3月払い(3/4) [変更前]
        - 利用月2026-02(VIEW): 2/24 > 5日 → 4月払い(4/4) [変更前]
        - 利用月2026-03(楽天): 3/24 → 月末締め → 4月払い(4/27) [変更後]
        ※ 4月に2つ（VIEW 4/4とrakuten 4/27）が入るのは正常（別カード）
        """
        test_cases = [
            (24, '2026-01', 'view_card', '2026-03'),
            (24, '2026-02', 'view_card', '2026-04'),
            (24, '2026-03', 'rakuten_card', '2026-04'),  # 4月に2つ目
            (24, '2026-04', 'rakuten_card', '2026-05'),
        ]

        for payment_day, ym, card, expected in test_cases:
            result = calculate_billing_month_for_purchase(payment_day, ym, card)
            self.assertEqual(result, expected,
                f'payment_day={payment_day} ym={ym} card={card}: '
                f'expected={expected} got={result}')

    def test_claude_view_to_rakuten_full_simulation(self):
        """Claude(payment_day=28)をVIEW→楽天に変更

        期待動作:
        - VIEW: 28 > 5 → 翌々月
        - 楽天: 月末締め → 翌月
        """
        test_cases = [
            (28, '2026-01', 'view_card', '2026-03'),
            (28, '2026-02', 'view_card', '2026-04'),
            (28, '2026-03', 'rakuten_card', '2026-04'),
            (28, '2026-04', 'rakuten_card', '2026-05'),
        ]

        for payment_day, ym, card, expected in test_cases:
            result = calculate_billing_month_for_purchase(payment_day, ym, card)
            self.assertEqual(result, expected,
                f'payment_day={payment_day} ym={ym} card={card}: '
                f'expected={expected} got={result}')


class CreditEstimateListFilterTests(TestCase):
    """credit_estimate_list パイプラインの定期デフォルト表示フィルタのテスト"""

    def setUp(self):
        # VIEWカード: closing_day=5（10日利用 > 5 → 翌々月払い）
        self.view_card = MonthlyPlanDefault(
            title='VIEWカード', card_id='view_card', is_active=True,
            closing_day=5, is_end_of_month=False, withdrawal_day=4, order=1
        )
        self.view_card.save()
        MonthlyPlanDefault.objects.filter(pk=self.view_card.pk).update(key='view_card')

        # 楽天カード: is_end_of_month=True（月末締め → 翌月払い）
        self.rakuten_card = MonthlyPlanDefault(
            title='楽天カード', card_id='rakuten_card', is_active=True,
            closing_day=None, is_end_of_month=True, withdrawal_day=27, order=2
        )
        self.rakuten_card.save()
        MonthlyPlanDefault.objects.filter(pk=self.rakuten_card.pk).update(key='rakuten_card')

        # 定期デフォルト A: payment_day=10, VIEWカード
        # 2026-03利用 → billing_month=2026-05（10 > 5 なので翌々月）
        self.default_view = CreditDefault.objects.create(
            key='default_view_test', label='VIEWサービス',
            card_type='view_card', amount=1000, payment_day=10, is_active=True,
        )

        # 定期デフォルト B: payment_day=10, 楽天カード
        # 2026-03利用 → billing_month=2026-04（月末締め → 翌月）
        self.default_rakuten = CreditDefault.objects.create(
            key='default_rakuten_test', label='楽天サービス',
            card_type='rakuten_card', amount=2000, payment_day=10, is_active=True,
        )

    def _run_pipeline(self, today_dt):
        """パイプライン4関数を直接呼び出して (current, future, past, current_str) を返す"""
        from collections import OrderedDict

        card_labels = {}
        card_due_days = {}
        for item in get_active_card_defaults():
            if item.card_id:
                card_labels[item.card_id] = item.title
                card_labels[item.key] = item.title
                if item.withdrawal_day:
                    card_due_days[item.card_id] = item.withdrawal_day
                    card_due_days[item.key] = item.withdrawal_day

        estimates = list(CreditEstimate.objects.all().order_by('-year_month', 'card_type', 'due_date', 'created_at'))
        credit_defaults = list(CreditDefault.objects.filter(is_active=True).order_by('payment_day', 'id'))
        overrides = DefaultChargeOverride.objects.select_related('default').all()
        override_map = {
            (ov.default_id, ov.year_month): {
                'amount': ov.amount, 'card_type': ov.card_type,
                'is_split_payment': ov.is_split_payment,
                'purchase_date_override': ov.purchase_date_override,
                'is_usd': ov.is_usd, 'usd_amount': ov.usd_amount,
            }
            for ov in overrides
        }

        current_year_month = f"{today_dt.year}-{today_dt.month:02d}"
        summary, existing_billing_months = _build_estimate_summary(
            estimates, card_labels, card_due_days, today_dt
        )
        candidate_pairs, candidate_usage_months = _collect_default_candidates(
            credit_defaults, override_map, existing_billing_months, current_year_month
        )
        _inject_default_entries_to_summary(
            summary, credit_defaults, override_map,
            candidate_pairs, candidate_usage_months,
            card_labels, card_due_days, today_dt, current_year_month
        )
        return _sort_and_split_summary(summary, card_due_days, today_dt)

    def test_same_usage_month_different_cards_filtered_separately(self):
        """過去の同じ利用月でもカード別に billing_month フィルタが独立して適用される

        VIEW締め日（2026-03-05）前のシナリオ（today=2026-03-02）で 2026-02 利用:
        - VIEWカード（payment_day=10 > closing_day=5）→ billing_month=2026-04
        - 楽天カード（月末締め）→ billing_month=2026-03

        2026-04 にのみ手動入力がある場合:
        - VIEWの定期（2026-02利用）は 2026-04 に表示される（手動入力あり・締め日未到来）
        - 楽天の定期（2026-02利用）は表示されない（手動入力なし・過去利用月）
        """
        # VIEW の 2026-02 締め日（2026-03-05）未到来
        today_dt = dt_module.datetime(2026, 3, 2, 12, 0, 0, tzinfo=dt_module.timezone.utc)

        DefaultChargeOverride.objects.create(
            default=self.default_view, year_month='2026-02', amount=1000, card_type='view_card',
        )
        DefaultChargeOverride.objects.create(
            default=self.default_rakuten, year_month='2026-02', amount=2000, card_type='rakuten_card',
        )
        # VIEW 2026-02 利用の手動入力（billing_month=2026-04）→ existing_billing_months に 2026-04 を追加
        CreditEstimate.objects.create(
            description='手動入力', amount=5000, year_month='2026-02',
            billing_month='2026-04', card_type='view_card', is_bonus_payment=False,
        )

        current_summary, future_summary, past_summary, _ = self._run_pipeline(today_dt)
        all_sections = (current_summary, future_summary, past_summary)

        # VIEW 2026-02 分は billing_month=2026-04（手動入力あり・締め日前）→ 表示される
        # 引き落とし 4/4(土)→4/6 は 3/25〜4/24 の期間（2026-03）で、today(3/2)の期間 2026-02 より未来
        view_group = self._find_card_group(all_sections, '2026-04', 'view_card')
        self.assertIsNotNone(view_group, '2026-04 の VIEW定期は手動入力があるので表示されるべき')
        self.assertIn('2026-03', future_summary)
        self.assertIs(future_summary['2026-03'].get('view_card'), view_group)

        # 楽天 2026-02 分は billing_month=2026-03（手動入力なし・過去利用月）→ 表示されない
        rakuten_group = self._find_card_group(all_sections, '2026-03', 'rakuten_card')
        self.assertIsNone(rakuten_group, '2026-03 の楽天定期は手動入力がないため表示されないべき')

    def test_bonus_payment_does_not_unlock_defaults(self):
        """ボーナス払いの billing_month は定期デフォルト表示のトリガーにならない

        ボーナス払いが 2026-08 にあっても、2026-06利用の定期デフォルトが
        2026-08 に表示されてはいけない。
        """
        today_dt = dt_module.datetime(2026, 3, 8, 12, 0, 0, tzinfo=dt_module.timezone.utc)

        DefaultChargeOverride.objects.create(
            default=self.default_view, year_month='2026-06', amount=1000, card_type='view_card',
        )
        CreditEstimate.objects.create(
            description='ボーナス払い', amount=50000, year_month='2026-01',
            billing_month='2026-08', card_type='view_card', is_bonus_payment=True,
        )

        _, future_summary, _, _ = self._run_pipeline(today_dt)

        for key, cards in future_summary.items():
            for card_key, card_data in cards.items():
                if card_data['year_month'] == '2026-08':
                    if not card_data.get('is_bonus_section', False):
                        default_entries = [e for e in card_data['entries'] if getattr(e, 'is_default', False)]
                        self.assertEqual(len(default_entries), 0,
                            f'2026-08 の通常払いセクション({card_key})に定期デフォルトが表示されるべきではない')

    def test_manual_input_month_shows_defaults(self):
        """手動入力がある月には対応する定期デフォルトが正しく表示される"""
        today_dt = dt_module.datetime(2026, 3, 8, 12, 0, 0, tzinfo=dt_module.timezone.utc)

        DefaultChargeOverride.objects.create(
            default=self.default_rakuten, year_month='2026-03', amount=2000, card_type='rakuten_card',
        )
        CreditEstimate.objects.create(
            description='手動入力', amount=3000, year_month='2026-03',
            billing_month='2026-04', card_type='rakuten_card', is_bonus_payment=False,
        )

        _, future_summary, _, _ = self._run_pipeline(today_dt)

        card_data = self._find_card_group((future_summary,), '2026-04', 'rakuten_card')
        self.assertIsNotNone(card_data, '2026-04 は手動入力があるので表示されるべき')

        found_default = any(getattr(entry, 'is_default', False) for entry in card_data['entries'])
        self.assertTrue(found_default, '2026-04 に楽天の定期デフォルトが表示されるべき')

    def test_sections_grouped_by_payment_period_25th(self):
        """セクションは引き落とし日の 25日〜翌月24日 単位でまとまり、開始月の名前になる

        today=2026-01-26 → 今の期間は 2026-01（1/25〜2/24）
        - VIEW billing 2026-03 → 3/4 引落 → 2026-02（2/25〜3/24）
        - 楽天 billing 2026-02 → 2/27 引落 → 2026-02（2/25〜3/24）
        - VIEW ボーナス払い 2/10 引落 → 2026-01（今の期間）
        """
        today_dt = dt_module.datetime(2026, 1, 26, 12, 0, 0, tzinfo=dt_module.timezone.utc)

        CreditEstimate.objects.create(
            description='VIEW手動', amount=5000, year_month='2026-01',
            billing_month='2026-03', card_type='view_card', is_bonus_payment=False,
        )
        CreditEstimate.objects.create(
            description='楽天手動', amount=3000, year_month='2026-01',
            billing_month='2026-02', card_type='rakuten_card', is_bonus_payment=False,
        )
        CreditEstimate.objects.create(
            description='ボーナス払い', amount=7000, year_month='2026-01',
            due_date=date(2026, 2, 10), card_type='view_card', is_bonus_payment=True,
        )

        current_summary, future_summary, _, current_period = self._run_pipeline(today_dt)

        self.assertEqual(current_period, '2026-01')
        self.assertEqual(list(current_summary.keys()), ['2026-01'])
        self.assertIn('view_card_bonus', current_summary['2026-01'])

        feb_period = future_summary.get('2026-02', {})
        self.assertEqual(feb_period['rakuten_card']['year_month'], '2026-02')
        self.assertEqual(feb_period['view_card']['year_month'], '2026-03')
        # 期間内は引き落とし日順（2/27 楽天 → 3/4 VIEW）
        keys = list(feb_period.keys())
        self.assertLess(keys.index('rakuten_card'), keys.index('view_card'))

    def test_total_breakdown_split_carryover_and_current(self):
        """合計の内訳: 分割2回目を「先月分割分」、それ以外を「今月分」として集計する"""
        today_dt = dt_module.datetime(2026, 1, 26, 12, 0, 0, tzinfo=dt_module.timezone.utc)

        CreditEstimate.objects.create(
            description='分割2回目', amount=4000, year_month='2026-01',
            billing_month='2026-03', card_type='view_card',
            is_split_payment=True, split_payment_part=2, split_payment_group='g1',
        )
        CreditEstimate.objects.create(
            description='分割1回目', amount=6000, year_month='2026-02',
            billing_month='2026-03', card_type='view_card',
            is_split_payment=True, split_payment_part=1, split_payment_group='g2',
        )
        CreditEstimate.objects.create(
            description='通常', amount=1000, year_month='2026-02',
            billing_month='2026-03', card_type='view_card',
        )
        CreditEstimate.objects.create(
            description='分割なし', amount=3000, year_month='2026-01',
            billing_month='2026-02', card_type='rakuten_card',
        )

        sections = self._run_pipeline(today_dt)[:3]

        view_group = self._find_card_group(sections, '2026-03', 'view_card')
        self.assertEqual(view_group['split_carryover_total'], 4000)
        # 今月分 = 分割1回目 + 通常 + setUp の VIEW 定期項目（分割2回目以外すべて）
        expected_current = sum(
            e.amount for e in view_group['entries'] if getattr(e, 'split_payment_part', None) != 2
        )
        self.assertGreaterEqual(expected_current, 7000)
        self.assertEqual(view_group['current_total'], expected_current)
        self.assertEqual(view_group['split_carryover_total'] + view_group['current_total'], view_group['total'])

        rakuten_group = self._find_card_group(sections, '2026-02', 'rakuten_card')
        self.assertEqual(rakuten_group['split_carryover_total'], 0)
        self.assertEqual(rakuten_group['current_total'], rakuten_group['total'])

    @staticmethod
    def _find_card_group(sections, billing_month, card_key):
        """表示期間に関係なく、請求月とカードでカードグループを探す"""
        for section in sections:
            for cards in section.values():
                for card_data in cards.values():
                    if card_data['year_month'] == billing_month and card_data.get('card_key') == card_key:
                        return card_data
        return None


class CreditEstimatePeriodTests(TestCase):
    """get_credit_estimate_period: 25日〜翌月24日を開始月の名前で返す"""

    def test_period_boundaries(self):
        cases = [
            (date(2026, 12, 24), '2026-11'),
            (date(2026, 12, 25), '2026-12'),
            (date(2027, 1, 24), '2026-12'),
            (date(2027, 1, 25), '2027-01'),
            (date(2026, 1, 1), '2025-12'),
            (date(2026, 2, 28), '2026-02'),
        ]
        for d, expected in cases:
            self.assertEqual(get_credit_estimate_period(d), expected, str(d))


class DefaultEntryTests(TestCase):
    """DefaultEntry クラスのユニットテスト"""

    def _make_default(self, amount=5000, payment_day=10):
        return CreditDefault.objects.create(
            key='test_card',
            label='テストカード',
            card_type='test_card',
            amount=amount,
            payment_day=payment_day,
            is_active=True,
        )

    def test_normal_amount(self):
        default = self._make_default(amount=5000)
        override_data = {'amount': 6000, 'card_type': 'test_card', 'is_split_payment': False,
                         'purchase_date_override': None, 'is_usd': False, 'usd_amount': None}
        entry = DefaultEntry(default, '2026-05', override_data, 'test_card')
        self.assertEqual(entry.amount, 6000)
        self.assertEqual(entry.original_amount, 6000)
        self.assertFalse(entry.is_split_payment)

    def test_no_override_uses_default_amount(self):
        default = self._make_default(amount=5000)
        entry = DefaultEntry(default, '2026-05', None, 'test_card')
        self.assertEqual(entry.amount, 5000)

    def test_split_payment_part1(self):
        default = self._make_default(amount=10000)
        override_data = {'amount': 10000, 'card_type': 'test_card', 'is_split_payment': True,
                         'purchase_date_override': None, 'is_usd': False, 'usd_amount': None}
        entry = DefaultEntry(default, '2026-05', override_data, 'test_card',
                             split_part=1, total_amount=10000, original_year_month='2026-04')
        # 2回目 = (10000 // 2) // 100 * 100 = 5000
        # 1回目 = 10000 - 5000 = 5000
        self.assertEqual(entry.amount, 5000)
        self.assertEqual(entry.original_amount, 10000)

    def test_split_payment_part2(self):
        default = self._make_default(amount=9800)
        override_data = {'amount': 9800, 'card_type': 'test_card', 'is_split_payment': True,
                         'purchase_date_override': None, 'is_usd': False, 'usd_amount': None}
        entry = DefaultEntry(default, '2026-06', override_data, 'test_card',
                             split_part=2, total_amount=9800, original_year_month='2026-04')
        # 2回目 = (9800 // 2) // 100 * 100 = (4900) // 100 * 100 = 4900
        self.assertEqual(entry.amount, 4900)

    def test_due_date_calculation(self):
        default = self._make_default(payment_day=10)
        entry = DefaultEntry(default, '2026-05', None, 'test_card')
        self.assertEqual(entry.due_date, date(2026, 5, 10))

    def test_due_date_clamped_to_month_end(self):
        default = self._make_default(payment_day=31)
        entry = DefaultEntry(default, '2026-02', None, 'test_card')
        self.assertEqual(entry.due_date, date(2026, 2, 28))

    def test_description_with_split(self):
        default = self._make_default()
        entry = DefaultEntry(default, '2026-06', None, 'test_card',
                             split_part=2, total_amount=10000, original_year_month='2026-04')
        self.assertIn('4月分', entry.description)

    def test_flags(self):
        default = self._make_default()
        entry = DefaultEntry(default, '2026-05', None, 'test_card')
        self.assertIsNone(entry.pk)
        self.assertTrue(entry.is_default)
        self.assertFalse(entry.is_bonus_payment)


class BuildPlanTimelineTests(TestCase):
    """_build_plan_timeline() のユニットテスト"""

    def _make_plan(self, year_month='2026-05'):
        plan = MonthlyPlan.objects.create(year_month=year_month)
        plan.has_savings = False
        return plan

    def test_balance_accumulates_correctly(self):
        plan = self._make_plan('2026-06')
        today = date(2026, 5, 1)  # 過去月なので全行表示
        transactions = [
            {'date': date(2026, 6, 10), 'name': '給与', 'amount': 300000,
             'is_view_card': False, 'is_excluded': False},
            {'date': date(2026, 6, 25), 'name': '家賃', 'amount': -100000,
             'is_view_card': False, 'is_excluded': False},
        ]
        timeline, past_timeline, balance, savings = _build_plan_timeline(
            plan, transactions, current_balance=500000, cumulative_savings=0,
            savings_amount=0, today=today, current_year_month='2026-05',
            reached_current_month=True,
        )
        self.assertEqual(len(timeline), 2)
        self.assertEqual(timeline[0]['balance'], 800000)
        self.assertEqual(timeline[1]['balance'], 700000)
        self.assertEqual(balance, 700000)

    def test_excluded_transaction_skipped_in_balance(self):
        plan = self._make_plan('2026-06')
        today = date(2026, 5, 1)
        transactions = [
            {'date': date(2026, 6, 15), 'name': 'カード繰上返済', 'amount': -50000,
             'is_view_card': False, 'is_excluded': True},
        ]
        timeline, _, balance, _ = _build_plan_timeline(
            plan, transactions, current_balance=200000, cumulative_savings=0,
            savings_amount=0, today=today, current_year_month='2026-05',
            reached_current_month=True,
        )
        self.assertEqual(len(timeline), 1)
        self.assertEqual(balance, 200000)  # is_excluded なので残高変動なし

    def test_past_transactions_go_to_past_timeline(self):
        plan = self._make_plan('2026-05')
        today = date(2026, 5, 20)
        transactions = [
            {'date': date(2026, 5, 10), 'name': '給与', 'amount': 300000,
             'is_view_card': False, 'is_excluded': False},
            {'date': date(2026, 5, 25), 'name': '家賃', 'amount': -100000,
             'is_view_card': False, 'is_excluded': False},
        ]
        timeline, past_timeline, _, _ = _build_plan_timeline(
            plan, transactions, current_balance=500000, cumulative_savings=0,
            savings_amount=0, today=today, current_year_month='2026-05',
            reached_current_month=True,
        )
        self.assertEqual(len(past_timeline), 1)  # 5/10 のみ過去
        self.assertEqual(len(timeline), 1)        # 5/25 のみ未来

    def test_savings_tracked_separately(self):
        plan = self._make_plan('2026-06')
        plan.has_savings = True
        today = date(2026, 5, 1)
        transactions = [
            {'date': date(2026, 6, 1), 'name': '定期預金', 'amount': -30000,
             'is_view_card': False, 'is_excluded': False, 'is_savings': True},
        ]
        timeline, _, balance, savings = _build_plan_timeline(
            plan, transactions, current_balance=500000, cumulative_savings=0,
            savings_amount=30000, today=today, current_year_month='2026-05',
            reached_current_month=True,
        )
        self.assertEqual(savings, 30000)
        self.assertEqual(balance, 500000)  # savings は balance に含まれない
        self.assertEqual(timeline[0]['balance'], 470000)  # main_balance = 500000 - 30000


class ParseYearMonthTests(TestCase):
    """parse_year_month ユーティリティのテスト"""

    def test_normal(self):
        self.assertEqual(parse_year_month('2026-03'), (2026, 3))

    def test_january_zero_padded(self):
        self.assertEqual(parse_year_month('2025-01'), (2025, 1))

    def test_december(self):
        self.assertEqual(parse_year_month('2024-12'), (2024, 12))


class GetActiveConfigTests(TestCase):
    """get_active_config ヘルパーのテスト"""

    def test_returns_none_when_no_config(self):
        self.assertIsNone(get_active_config())

    def test_returns_active_config(self):
        config = SimulationConfig.objects.create(
            initial_balance=100000, is_active=True,
            start_date=date.today(), simulation_months=12
        )
        result = get_active_config()
        self.assertEqual(result.pk, config.pk)

    def test_ignores_inactive_config(self):
        SimulationConfig.objects.create(
            initial_balance=100000, is_active=False,
            start_date=date.today(), simulation_months=12
        )
        self.assertIsNone(get_active_config())


class AdvanceYearMonthTests(TestCase):
    """_advance_year_month ヘルパーのテスト"""

    def test_within_year(self):
        self.assertEqual(_advance_year_month(2026, 3, 2), '2026-05')

    def test_year_boundary(self):
        self.assertEqual(_advance_year_month(2025, 11, 2), '2026-01')

    def test_december_plus_one(self):
        self.assertEqual(_advance_year_month(2026, 12, 1), '2027-01')

    def test_offset_zero(self):
        self.assertEqual(_advance_year_month(2026, 6, 0), '2026-06')


class SplitPaymentEditTests(TestCase):
    """分割済み見積りの編集で金額が再分割されないことのテスト"""

    def setUp(self):
        card = MonthlyPlanDefault(
            title='VIEWカード', card_id='view_card', is_active=True,
            closing_day=5, is_end_of_month=False, withdrawal_day=4, order=1
        )
        card.save()
        MonthlyPlanDefault.objects.filter(pk=card.pk).update(key='item_6')

    def _post_data(self, amount, purchase_date):
        return {
            'card_type': 'item_6', 'description': 'テスト', 'amount': amount,
            'purchase_date': purchase_date, 'is_split_payment': 'on',
        }

    def _create_split(self, amount=10050):
        from .forms import CreditEstimateForm
        form = CreditEstimateForm(self._post_data(amount, '2026-01-10'))
        self.assertTrue(form.is_valid(), form.errors)
        return form.save()

    def _parts(self, group):
        return {p.split_payment_part: p for p in CreditEstimate.objects.filter(split_payment_group=group)}

    def test_date_only_edit_keeps_amounts(self):
        from .forms import CreditEstimateForm
        first = self._create_split()
        before = {k: p.amount for k, p in self._parts(first.split_payment_group).items()}
        self.assertEqual(before, {1: 5050, 2: 5000})

        for part in (1, 2):
            target = self._parts(first.split_payment_group)[part]
            form = CreditEstimateForm(self._post_data(10050, '2026-01-20'), instance=target)
            self.assertTrue(form.is_valid(), form.errors)
            form.save()

            parts = self._parts(first.split_payment_group)
            self.assertEqual({k: p.amount for k, p in parts.items()}, before)
            self.assertEqual(parts[1].purchase_date, date(2026, 1, 20))
            self.assertEqual(parts[2].purchase_date, date(2026, 1, 20))
            self.assertEqual(parts[1].billing_month, '2026-03')
            self.assertEqual(parts[2].billing_month, '2026-04')

    def test_amount_change_resplits(self):
        from .forms import CreditEstimateForm
        first = self._create_split()
        form = CreditEstimateForm(self._post_data(20000, '2026-01-10'), instance=first)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        parts = self._parts(first.split_payment_group)
        self.assertEqual({k: p.amount for k, p in parts.items()}, {1: 10000, 2: 10000})

    def test_past_transactions_shows_group_total_when_only_first_part_closed(self):
        """1回目だけ締め済みでも、過去明細の編集ボタンには分割前の合計額が入る"""
        today = date.today()
        month_start = today.replace(day=1)
        if today.day <= 5:
            month_start = (month_start - timedelta(days=1)).replace(day=1)
        from .forms import CreditEstimateForm
        form = CreditEstimateForm(self._post_data(10050, month_start.isoformat()))
        self.assertTrue(form.is_valid(), form.errors)
        form.save()

        response = Client().get(reverse('budget_app:past_transactions'))
        content = response.content.decode()
        self.assertIn('data-amount="10050"', content)
        self.assertNotIn('data-amount="5050"', content)


class DbBackupTests(TestCase):
    """設定画面のDBバックアップ（ローカル専用・ダウンロード方式）"""

    PG_SETTINGS = {
        'ENGINE': 'django.db.backends.postgresql', 'NAME': 'budget_simulator',
        'USER': 'postgres', 'PASSWORD': 'secret', 'HOST': 'db', 'PORT': 5432,
    }

    @staticmethod
    def _fake_pg_dump(returncode=0, stderr='', write=b'PGDMP'):
        import subprocess

        def run(cmd, **kwargs):
            out = next(a.split('=', 1)[1] for a in cmd if a.startswith('--file='))
            with open(out, 'wb') as f:
                f.write(write)
            return subprocess.CompletedProcess(cmd, returncode, '', stderr)
        return run

    def test_create_backup_passes_password_via_env(self):
        from .db_backup import create_db_backup
        with patch('budget_app.db_backup.subprocess.run', side_effect=self._fake_pg_dump()) as run:
            path = create_db_backup(self.PG_SETTINGS)
        self.addCleanup(path.unlink, missing_ok=True)

        self.assertEqual(path.read_bytes(), b'PGDMP')
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[0], 'pg_dump')
        self.assertIn('--format=custom', cmd)
        self.assertIn('--host=db', cmd)
        self.assertNotIn('secret', ' '.join(cmd))
        self.assertEqual(run.call_args.kwargs['env']['PGPASSWORD'], 'secret')

    def test_create_backup_failure_removes_temp_file(self):
        from pathlib import Path
        from .db_backup import create_db_backup, DbBackupError
        created = []
        fake = self._fake_pg_dump(returncode=1, stderr='pg_dump: error: server version mismatch')

        def run(cmd, **kwargs):
            created.append(next(a.split('=', 1)[1] for a in cmd if a.startswith('--file=')))
            return fake(cmd, **kwargs)

        with patch('budget_app.db_backup.subprocess.run', side_effect=run):
            with self.assertRaisesMessage(DbBackupError, 'server version mismatch'):
                create_db_backup(self.PG_SETTINGS)
        self.assertFalse(Path(created[0]).exists())

    def test_create_backup_rejects_non_postgresql(self):
        from .db_backup import create_db_backup, DbBackupError
        with self.assertRaises(DbBackupError):
            create_db_backup({'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'})

    def test_make_backup_filename(self):
        from .db_backup import make_backup_filename
        now = dt_module.datetime(2026, 12, 24, 3, 4, 5, tzinfo=dt_module.timezone.utc)
        self.assertEqual(make_backup_filename(now), 'future_budget_simulator_20261224_120405.dump')

    def test_view_returns_404_when_disabled(self):
        with override_settings(DB_BACKUP_ENABLED=False), \
                patch('budget_app.views.create_db_backup') as create:
            response = Client().post(reverse('budget_app:db_backup'))
        self.assertEqual(response.status_code, 404)
        create.assert_not_called()

    def test_view_rejects_get(self):
        with override_settings(DB_BACKUP_ENABLED=True):
            response = Client().get(reverse('budget_app:db_backup'))
        self.assertEqual(response.status_code, 405)

    def test_view_requires_csrf_token(self):
        with override_settings(DB_BACKUP_ENABLED=True), \
                patch('budget_app.views.create_db_backup') as create:
            response = Client(enforce_csrf_checks=True).post(reverse('budget_app:db_backup'))
        self.assertEqual(response.status_code, 403)
        create.assert_not_called()

    def test_view_downloads_file_and_leaves_nothing_on_server(self):
        import tempfile
        from pathlib import Path
        fd, name = tempfile.mkstemp(suffix='.dump')
        with open(fd, 'wb') as f:
            f.write(b'PGDMP-data')
        tmp = Path(name)
        self.addCleanup(tmp.unlink, missing_ok=True)

        with override_settings(DB_BACKUP_ENABLED=True), \
                patch('budget_app.views.create_db_backup', return_value=tmp):
            response = Client().post(reverse('budget_app:db_backup'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(b''.join(response.streaming_content), b'PGDMP-data')
        response.close()
        self.assertIn('attachment', response['Content-Disposition'])
        self.assertRegex(response['X-Backup-Filename'], r'^future_budget_simulator_\d{8}_\d{6}\.dump$')
        self.assertFalse(tmp.exists(), 'サーバーに一時ファイルが残らないこと')

    def test_view_failure_returns_json_error(self):
        from .db_backup import DbBackupError
        with override_settings(DB_BACKUP_ENABLED=True), \
                patch('budget_app.views.create_db_backup', side_effect=DbBackupError('pg_dump が見つかりません。')):
            response = Client().post(reverse('budget_app:db_backup'))
        self.assertEqual(response.status_code, 500)
        self.assertIn('pg_dump が見つかりません', response.json()['message'])

    def test_config_page_shows_button_only_when_enabled(self):
        url = reverse('budget_app:config')
        with override_settings(DB_BACKUP_ENABLED=False):
            self.assertNotContains(Client().get(url), 'id="dbBackupForm"')
        with override_settings(DB_BACKUP_ENABLED=True):
            self.assertContains(Client().get(url), 'id="dbBackupForm"')


class PlanItemBulkEditTests(TestCase):
    """項目ごとに月ごとの額をまとめて編集する画面"""

    TODAY = date(2027, 2, 15)

    def setUp(self):
        item = MonthlyPlanDefault(title='楽天カード', is_active=True, amount=5070, withdrawal_day=27, order=1)
        item.save()
        self.item = MonthlyPlanDefault.objects.get(pk=item.pk)
        self.key = self.item.key
        for ym, amount in [('2027-01', 19077), ('2027-02', 12604), ('2027-03', 12604), ('2027-04', 12604)]:
            MonthlyPlan.objects.create(year_month=ym, items={self.key: amount, 'other': 1})
        self.url = reverse('budget_app:plan_item_bulk_edit')
        patcher = patch('budget_app.views.timezone.localdate', return_value=self.TODAY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _amount(self, ym):
        return MonthlyPlan.objects.get(year_month=ym).items.get(self.key)

    def _post(self, amounts, origs=None, client=None, key=None):
        data = {'key': key or self.key}
        for ym, value in amounts.items():
            data[f'amount_{ym}'] = value
            data[f'orig_{ym}'] = (origs or {}).get(ym, self._amount(ym) if MonthlyPlan.objects.filter(year_month=ym).exists() else 0)
        return (client or Client()).post(self.url, data)

    # 正常系
    def test_get_lists_current_and_future_months_only(self):
        response = Client().get(self.url, {'key': self.key})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([r['year_month'] for r in response.context['rows']], ['2027-02', '2027-03', '2027-04'])

    def test_post_updates_only_changed_months_and_key(self):
        response = self._post({'2027-02': '12604', '2027-03': '8000', '2027-04': '5070'})
        self.assertRedirects(response, f'{self.url}?key={self.key}', fetch_redirect_response=False)
        self.assertEqual(self._amount('2027-02'), 12604)
        self.assertEqual(self._amount('2027-03'), 8000)
        self.assertEqual(self._amount('2027-04'), 5070)
        self.assertEqual(MonthlyPlan.objects.get(year_month='2027-04').items['other'], 1)
        self.assertEqual(self._amount('2027-01'), 19077)

    def test_post_without_changes_reports_no_change(self):
        from django.contrib.messages import get_messages
        response = self._post({'2027-03': '12604'})
        msgs = [str(m) for m in get_messages(response.wsgi_request)]
        self.assertIn('変更はありませんでした。', msgs)

    # 異常系
    def test_non_integer_amount_is_rejected_and_nothing_saved(self):
        self._post({'2027-03': '8000', '2027-04': 'abc'})
        self.assertEqual(self._amount('2027-03'), 12604)
        self.assertEqual(self._amount('2027-04'), 12604)

    def test_unknown_key_is_rejected(self):
        response = Client().get(self.url, {'key': 'item_999999'})
        self.assertRedirects(response, self.url, fetch_redirect_response=False)

    def test_conflict_when_changed_after_page_load_saves_nothing(self):
        # 画面表示時は 12604 だったが、その後 2027-04 が別操作で 9999 に変わった
        plan = MonthlyPlan.objects.get(year_month='2027-04')
        plan.items[self.key] = 9999
        plan.save()
        self._post({'2027-03': '5070', '2027-04': '5070'}, origs={'2027-03': 12604, '2027-04': 12604})
        self.assertEqual(self._amount('2027-03'), 12604)
        self.assertEqual(self._amount('2027-04'), 9999)

    # 境界値
    def test_amount_limit_and_zero_negative(self):
        self._post({'2027-03': '1000000000'})
        self.assertEqual(self._amount('2027-03'), 12604)
        self._post({'2027-03': '999999999', '2027-04': '0'})
        self.assertEqual(self._amount('2027-03'), 999999999)
        self.assertEqual(self._amount('2027-04'), 0)
        self._post({'2027-04': '-500'})
        self.assertEqual(self._amount('2027-04'), -500)

    def test_current_month_is_editable_but_previous_month_is_not(self):
        self._post({'2027-02': '100'})
        self.assertEqual(self._amount('2027-02'), 100)
        self._post({'2027-01': '100', '2027-03': '200'}, origs={'2027-01': 19077, '2027-03': 12604})
        self.assertEqual(self._amount('2027-01'), 19077)
        self.assertEqual(self._amount('2027-03'), 12604)

    def test_uncreated_month_is_not_created(self):
        self._post({'2027-05': '100'}, origs={'2027-05': 0})
        self.assertFalse(MonthlyPlan.objects.filter(year_month='2027-05').exists())

    # セキュリティ
    def test_csrf_token_required(self):
        response = self._post({'2027-03': '8000'}, client=Client(enforce_csrf_checks=True))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self._amount('2027-03'), 12604)

    def test_item_title_is_escaped(self):
        self.item.title = '<script>alert(1)</script>'
        self.item.save()
        response = Client().get(self.url, {'key': self.key})
        self.assertNotContains(response, '<script>alert(1)</script>')
        self.assertContains(response, '&lt;script&gt;alert(1)&lt;/script&gt;')


class SplitPaymentCardChangeTests(TestCase):
    """分割払いの見積りのカード種別変更（分割払い対応カード同士のみ可）"""

    def setUp(self):
        for title, key, order in [('ビックカメラSuicaカード', 'item_6', 1), ('ビューカード スタンダード', 'item_117', 2)]:
            card = MonthlyPlanDefault(title=title, card_id=key, is_active=True,
                                      closing_day=5, is_end_of_month=False, withdrawal_day=4, order=order)
            card.save()
            MonthlyPlanDefault.objects.filter(pk=card.pk).update(key=key, card_id=key)
        rakuten = MonthlyPlanDefault(title='楽天カード', card_id='item_8', is_active=True,
                                     closing_day=None, is_end_of_month=True, withdrawal_day=27, order=3)
        rakuten.save()
        MonthlyPlanDefault.objects.filter(pk=rakuten.pk).update(key='item_8', card_id='item_8')

        from .forms import CreditEstimateForm
        form = CreditEstimateForm({
            'card_type': 'item_6', 'description': '新幹線', 'amount': 14300,
            'purchase_date': '2026-11-28', 'is_split_payment': 'on',
        })
        self.assertTrue(form.is_valid(), form.errors)
        first = form.save()
        self.group = first.split_payment_group
        self.before = {p.split_payment_part: (p.billing_month, p.amount) for p in self._parts().values()}

    def _parts(self):
        return {p.split_payment_part: p for p in CreditEstimate.objects.filter(split_payment_group=self.group)}

    def _edit(self, part, card_type):
        target = self._parts()[part]
        return Client().post(reverse('budget_app:credit_estimate_edit', args=[target.pk]), {
            'card_type': card_type, 'description': '新幹線', 'amount': 14300,
            'purchase_date': '2026-11-28', 'is_split_payment': 'on',
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

    def _assert_changed_to(self, card_type):
        parts = self._parts()
        self.assertEqual({p.card_type for p in parts.values()}, {card_type})
        # 締め日・引き落とし日が同じカードなので請求月・金額は変わらない
        self.assertEqual({k: (p.billing_month, p.amount) for k, p in parts.items()}, self.before)

    def test_change_from_first_part_updates_both(self):
        response = self._edit(1, 'item_117')
        self.assertNotEqual(response.status_code, 400, response.content)
        self._assert_changed_to('item_117')

    def test_change_from_second_part_updates_both(self):
        response = self._edit(2, 'item_117')
        self.assertNotEqual(response.status_code, 400, response.content)
        self._assert_changed_to('item_117')

    def test_change_to_non_split_card_is_rejected(self):
        response = self._edit(2, 'item_8')
        self.assertEqual(response.status_code, 400)
        self.assertEqual({p.card_type for p in self._parts().values()}, {'item_6'})


class SplitToBonusPaymentTests(TestCase):
    """分割払い（2回払い）からボーナス払いへの変更"""

    def setUp(self):
        card = MonthlyPlanDefault(title='ビックカメラSuicaカード', card_id='item_6', is_active=True,
                                  closing_day=5, is_end_of_month=False, withdrawal_day=4, order=1,
                                  linked_bonus_payment_type='bic_camera')
        card.save()
        MonthlyPlanDefault.objects.filter(pk=card.pk).update(key='item_6', card_id='item_6')

        from .forms import CreditEstimateForm
        form = CreditEstimateForm({
            'card_type': 'item_6', 'description': 'ライブ', 'amount': 14300,
            'purchase_date': '2026-12-10', 'is_split_payment': 'on',
        })
        self.assertTrue(form.is_valid(), form.errors)
        self.group = form.save().split_payment_group

    def _edit_to_bonus(self, part):
        target = CreditEstimate.objects.get(split_payment_group=self.group, split_payment_part=part)
        return Client().post(reverse('budget_app:credit_estimate_edit', args=[target.pk]), {
            'card_type': 'item_6', 'description': 'ライブ', 'amount': 14300,
            'purchase_date': '2026-12-10', 'is_bonus_payment': 'on', 'bonus_payment_type': 'bic_camera',
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

    def _assert_single_bonus_entry(self):
        entries = list(CreditEstimate.objects.filter(description='ライブ'))
        self.assertEqual(len(entries), 1, [(e.split_payment_part, e.is_bonus_payment) for e in entries])
        e = entries[0]
        self.assertTrue(e.is_bonus_payment)
        self.assertFalse(e.is_split_payment)
        self.assertIsNone(e.split_payment_part)
        self.assertIsNone(e.split_payment_group)
        self.assertEqual(e.amount, 14300)
        # 12/6〜6/5 の利用は 8/4 支払い
        self.assertEqual(e.due_date, date(2027, 8, 4))
        self.assertEqual(e.billing_month, '2027-08')

    def test_from_first_part(self):
        response = self._edit_to_bonus(1)
        self.assertNotEqual(response.status_code, 400, response.content)
        self._assert_single_bonus_entry()

    def test_from_second_part(self):
        response = self._edit_to_bonus(2)
        self.assertNotEqual(response.status_code, 400, response.content)
        self._assert_single_bonus_entry()

    def test_second_part_back_to_normal_payment_leaves_single_entry(self):
        """2回目から分割を解除して通常払いに戻しても、二重に残らない"""
        target = CreditEstimate.objects.get(split_payment_group=self.group, split_payment_part=2)
        Client().post(reverse('budget_app:credit_estimate_edit', args=[target.pk]), {
            'card_type': 'item_6', 'description': 'ライブ', 'amount': 14300, 'purchase_date': '2026-12-10',
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        entries = list(CreditEstimate.objects.filter(description='ライブ'))
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertFalse(e.is_bonus_payment)
        self.assertIsNone(e.split_payment_part)
        self.assertEqual(e.amount, 14300)
        # 12/10 利用 → 1/5 締め → 2/4 支払い
        self.assertEqual(e.billing_month, '2027-02')
