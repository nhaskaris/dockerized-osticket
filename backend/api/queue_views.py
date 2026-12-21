from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from . import queues


class Queues(APIView):
    def get(self, request):
        staff = request.user.staff
        return Response({"queues": queues.tree(staff), "saved": queues.saved_searches(staff)})


class QueueCounts(APIView):
    def get(self, request):
        fresh = request.query_params.get("fresh", "") not in ("", "0", "false")
        return Response({"counts": queues.counts(request.user.staff, fresh)})


class SearchOptions(APIView):
    def get(self, request):
        return Response(queues.choices(request.user.staff))


class SavedSearchInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    adv = serializers.JSONField()


class SavedSearches(APIView):
    def post(self, request):
        data = SavedSearchInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        criteria = queues.adv_to_criteria(staff, data.validated_data["adv"])
        if not criteria:
            raise serializers.ValidationError({"adv": ["No criteria specified."]})
        queue = queues.create_saved_search(staff, data.validated_data["name"].strip(), criteria)
        response = Response({"id": queue.pk, "name": queues.display_title(queue)}, status=status.HTTP_201_CREATED)
        response["Location"] = f"/api/v1/saved-searches/{queue.pk}"
        return response


class SavedSearchItem(APIView):
    def delete(self, request, search_id: int):
        queues.delete_saved_search(request.user.staff, search_id)
        return Response(status=status.HTTP_204_NO_CONTENT)
