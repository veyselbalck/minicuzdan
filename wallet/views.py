from django.db import connection, transaction
from rest_framework import generics
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Account, Transfer
from .serializers import AccountSerializer, TransferSerializer


class AccountCreateView(generics.CreateAPIView):
    queryset = Account.objects.all()
    serializer_class = AccountSerializer


class AccountDetailView(generics.RetrieveAPIView):
    queryset = Account.objects.all()
    serializer_class = AccountSerializer


@api_view(["GET"])
def health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        return Response({"status": "ok", "db": "ok"})
    except Exception:
        return Response({"status": "error", "db": "down"}, status=503)


class TransferCreateView(APIView):
    def post(self, request):
        serializer = TransferSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        from_id = serializer.validated_data["from_account"].id
        to_id = serializer.validated_data["to_account"].id
        amount = serializer.validated_data["amount"]

        with transaction.atomic():
            locked = Account.objects.select_for_update().filter(id__in=[from_id, to_id]).order_by("id")
            accounts = {a.id: a for a in locked}
            sender, receiver = accounts[from_id], accounts[to_id]

            if sender.balance < amount:
                return Response({"detail": "Yetersiz bakiye."}, status=400)

            sender.balance -= amount
            receiver.balance += amount
            sender.save(update_fields=["balance"])
            receiver.save(update_fields=["balance"])
            transfer = Transfer.objects.create(from_account=sender, to_account=receiver, amount=amount)

        return Response(TransferSerializer(transfer).data, status=201)
