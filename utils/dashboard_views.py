from django.shortcuts import render

from verifier.utils import analytics_summary

def dashboard(request):

    stats = analytics_summary()

    return render(
        request,
        "dashboard/analytics.html",
        {"stats":stats}
    )