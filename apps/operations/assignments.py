from apps.accounts.models import User
from django.db.models import Q
from .models import DriverProfile, Producer, Route, Vehicle


def driver_profile(user):
    return DriverProfile.objects.filter(user=user).first()


def producer_route_ids(producer):
    return tuple(dict.fromkeys(
        ([producer.assigned_route_id] if producer.assigned_route_id else [])
        + [route.pk for route in producer.additional_routes.all()]
    ))


def assigned_routes(user):
    routes = Route.objects.filter(active=True)
    if user.is_superuser or user.role not in {User.Role.DRIVER, User.Role.COLLECTOR}:
        return routes
    profile = driver_profile(user)
    if profile:
        return routes.filter(driver_profiles=profile)
    if user.role == User.Role.COLLECTOR:
        return routes
    # Existing accounts without a profile keep their vehicle's default routes.
    return routes.filter(vehicles__driver=user, vehicles__active=True).distinct()


def assigned_vehicles(user):
    vehicles = Vehicle.objects.filter(active=True)
    if user.is_superuser or user.role not in {User.Role.DRIVER, User.Role.COLLECTOR}:
        return vehicles
    if user.role == User.Role.COLLECTOR and not driver_profile(user):
        return vehicles
    return vehicles.filter(driver=user)


def assigned_producers(user):
    producers = Producer.objects.filter(active=True)
    if user.is_superuser or user.role not in {User.Role.DRIVER, User.Role.COLLECTOR}:
        return producers
    profile = driver_profile(user)
    routes = assigned_routes(user)
    scope = (
        Q(assigned_driver=user)
        | Q(assigned_driver__isnull=True, assigned_route__in=routes)
        | Q(assigned_driver__isnull=True, additional_routes__in=routes)
        | Q(assigned_driver__isnull=True, assigned_route__isnull=True, additional_routes__isnull=True)
    )
    producers = producers.filter(scope).distinct()
    if profile and profile.producers.exists():
        return producers.filter(Q(driver_profiles=profile) | Q(assigned_driver=user)).distinct()
    return producers
