"""Shared assignment catalogue for vehicle and driver forms."""
from apps.accounts.models import User


def assignment_catalog():
    from .models import DriverProfile, Route, Vehicle
    profiles = {p.user_id: p for p in DriverProfile.objects.prefetch_related('routes')}
    vehicles = list(Vehicle.objects.filter(active=True))
    drivers = []
    for user in User.objects.filter(is_active=True, role__in=['DRIVER', 'COLLECTOR']):
        profile = profiles.get(user.pk)
        from .assignments import assigned_routes
        routes = set(assigned_routes(user).values_list('pk', flat=True))
        drivers.append({'id': str(user.pk), 'name': user.get_full_name() or user.username,
                        'document': profile.document_number if profile else '',
                        'phone': profile.phone if profile else '', 'routes': [str(r) for r in routes]})
    return {'drivers': drivers,
            'routes': [{'id': str(r.pk)} for r in Route.objects.filter(active=True)],
            'vehicles': [{'id': str(v.pk), 'driver': str(v.driver_id or ''), 'route': str(v.route_id or '')} for v in vehicles]}
