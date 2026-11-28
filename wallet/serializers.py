from decimal import Decimal

from rest_framework import serializers

from .models import Account, Transfer


class AccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = Account
        fields = ["id", "owner", "balance", "created_at"]
        read_only_fields = ["id", "created_at"]
        extra_kwargs = {"balance": {"min_value": Decimal("0")}}


class TransferSerializer(serializers.ModelSerializer):
    class Meta:
        model = Transfer
        fields = ["id", "from_account", "to_account", "amount", "created_at"]
    class Meta:
        model = Transfer
        fields = ["id", "from_account", "to_account", "amount", "created_at"]
        read_only_fields = ["id", "created_at"]
        extra_kwargs = {"amount": {"min_value": Decimal("0.01")}}

    def validate(self, data):
        if data["from_account"] == data["to_account"]:
            raise serializers.ValidationError("Gönderen ve alıcı aynı hesap olamaz.")
        return data
