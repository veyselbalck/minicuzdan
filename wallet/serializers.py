from decimal import Decimal

from rest_framework import serializers

from .models import Account


class AccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = Account
        fields = ["id", "owner", "balance", "created_at"]
        read_only_fields = ["id", "created_at"]
        extra_kwargs = {"balance": {"min_value": Decimal("0")}}
from decimal import Decimal

from rest_framework import serializers

from .models import Account


class AccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = Account
        fields = ["id", "owner", "balance", "created_at"]
        read_only_fields = ["id", "created_at"]
        extra_kwargs = {"balance": {"min_value": Decimal("0")}}
