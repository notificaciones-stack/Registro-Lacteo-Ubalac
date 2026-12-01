from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import DetailView, FormView, ListView, UpdateView
from django.views.generic.detail import SingleObjectMixin

from apps.accounts.mixins import RoleRequiredMixin
from apps.accounts.models import User
from apps.accounts.module_access import EDIT, VIEW, access_for
from apps.auditlog.models import AuditEvent
from apps.auditlog.services import record_event

from .forms import RouteScheduleForm
from .models import RouteSchedule
from .schedule_forms import ScheduleBatchForm, ScheduleCancelForm, ScheduleDayForm, ScheduleListFilters
from .services.notifications import schedule_email_recipients
from .services.planning import (
    booking_conflicts, bookings, lock_schedule_days, planning_catalog,
    save_batched_schedules, schedule_booking, tomorrow,
)
from .services.schedule_mail import latest_schedule_email, queue_schedule_email, supersede_schedule_email
from .services.schedule_xlsx import XLSX_CONTENT_TYPE, schedule_filename, schedule_xlsx, schedules_for_day
from .services.schedules import record_schedule_history, schedule_changes, schedule_pdf, schedule_snapshot


EDIT_ROLES = {User.Role.ADMIN, User.Role.SUPERVISOR}
READ_ROLES = EDIT_ROLES | {User.Role.LABORATORY}


def day_list_url(day):
    return f"{reverse('operations:schedule_list')}?date={day.isoformat()}"


def date_for_request(request, *, default=False):
    if default and "date" not in request.GET:
        return tomorrow()
    form = ScheduleDayForm(request.GET)
    return form.cleaned_data["date"] if form.is_valid() else None


def schedule_overview(day):
    schedules = (RouteSchedule.objects.filter(scheduled_date=day).exclude(status=RouteSchedule.Status.CANCELLED)
                 .select_related("driver", "route", "vehicle", "execution").prefetch_related("routes")
                 .annotate(producer_count=Count("producers")).order_by("shift", "route__name", "vehicle__plate", "pk"))
    groups = {shift: [] for shift in RouteSchedule.Shift.values}
    for schedule in schedules:
        groups[schedule.shift].append(schedule)
    return [(label, groups[shift]) for shift, label in RouteSchedule.Shift.choices]


def notify_result(request, item):
    if not item:
        return
    item.refresh_from_db(fields=["sent_at", "recipients", "superseded_at"])
    if item.superseded_at:
        messages.info(request, "El plan cambió. Revise el correo de la programación actual.")
    elif item.sent_at:
        messages.success(request, "El correo con el Excel de toda la fecha fue enviado.")
    elif not item.recipients:
        messages.warning(request, "El Excel quedó pendiente de envío: configure el correo de Operaciones o de Programaciones.")
    else:
        messages.info(request, "El Excel quedó pendiente de envío. Puede consultar el estado o volver a enviarlo desde Programaciones.")


class RouteScheduleListView(RoleRequiredMixin, ListView):
    allowed_roles = READ_ROLES
    model = RouteSchedule
    template_name = "operations/schedule_list.html"
    context_object_name = "schedules"
    paginate_by = 30

    def get_queryset(self):
        params = self.request.GET.copy()
        if "date" not in params:
            params["date"] = tomorrow().isoformat()
        self.filters = ScheduleListFilters(params)
        self.query = params.get("q", "").strip()
        qs = (
            super().get_queryset().select_related("driver", "route", "vehicle__route", "execution")
            .prefetch_related("routes").annotate(producer_count=Count("producers"))
            .order_by("-scheduled_date", "shift", "route__name", "vehicle__plate", "pk")
        )
        if not self.filters.is_valid():
            return qs.none()
        filters = self.filters.cleaned_data
        for query_name, field in (("date", "scheduled_date"), ("shift", "shift"), ("collection_type", "collection_type")):
            if filters[query_name]:
                qs = qs.filter(**{field: filters[query_name]})
        if filters.get("producer"):
            qs = qs.filter(producers=filters["producer"])
        if self.query:
            qs = qs.filter(
                Q(driver__username__icontains=self.query) | Q(driver__first_name__icontains=self.query)
                | Q(driver__last_name__icontains=self.query) | Q(route__name__icontains=self.query)
                | Q(vehicle__plate__icontains=self.query)
            )
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        day = self.filters.cleaned_data.get("date") if self.filters.is_valid() else None
        can_send = access_for(self.request.user).allows("planning", EDIT)
        context.update(
            filters=self.filters, query=self.query, selected_day=day, today=timezone.localdate(), tomorrow=tomorrow(),
            day_email=latest_schedule_email(day) if day and can_send else None,
            recipients_configured=bool(schedule_email_recipients()) if can_send else False,
        )
        return context


class RouteScheduleCreateView(RoleRequiredMixin, FormView):
    allowed_roles = EDIT_ROLES
    form_class = ScheduleBatchForm
    template_name = "operations/schedule_planner.html"

    def get_initial(self):
        return {
            "date": date_for_request(self.request) or tomorrow(),
            "assignments": [{"driver": self.request.GET.get("driver", "")[:36], "shift": "DAY", "collection_type": "MILK"}],
        }

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        form = context["form"]
        date_form = ScheduleDayForm({"date": form["date"].value()})
        day = date_form.cleaned_data["date"] if date_form.is_valid() else None
        access = access_for(self.request.user)
        context.update(
            catalog=planning_catalog(can_complete_route=access.allows("vehicles", EDIT)),
            can_view_vehicles=access.allows("vehicles", VIEW), occupied=bookings(day) if day else [],
            occupied_date=day.isoformat() if day else "", schedule_overview=schedule_overview(day) if day else [],
            recipients_configured=bool(schedule_email_recipients()),
        )
        return context

    def form_valid(self, form):
        values = form.cleaned_data
        day = values["date"]
        try:
            item = save_batched_schedules(
                day=day, rows=values["assignments"], user=self.request.user,
                send_email=values["send_email"], request=self.request,
            )
        except ValidationError as exc:
            form.add_error("assignments", exc)
            return self.form_invalid(form)
        count = len(values["assignments"])
        messages.success(self.request, f"Programación del {day:%d/%m/%Y} guardada. Asignaciones nuevas: {count}.")
        notify_result(self.request, item)
        return redirect(day_list_url(day))


class RouteScheduleAvailabilityView(RoleRequiredMixin, View):
    allowed_roles = EDIT_ROLES

    def get(self, request):
        day = date_for_request(request)
        if not day:
            return JsonResponse({"error": "Seleccione una fecha válida."}, status=400)
        response = JsonResponse({
            "bookings": bookings(day),
            "overview": render_to_string("operations/includes/schedule_overview.html", {"schedule_overview": schedule_overview(day)}),
        })
        response["Cache-Control"] = "no-store, private"
        return response


class RouteScheduleUpdateView(RoleRequiredMixin, UpdateView):
    allowed_roles = EDIT_ROLES
    model = RouteSchedule
    form_class = RouteScheduleForm
    template_name = "operations/schedule_form.html"

    def get_form_kwargs(self):
        self.original_day = self.object.scheduled_date
        return super().get_form_kwargs()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        value = context["form"]["scheduled_date"].value()
        day_form = ScheduleDayForm({"date": value})
        day = day_form.cleaned_data["date"] if day_form.is_valid() else None
        context["edit_producers"] = planning_catalog()["producers"]
        context["edit_bookings"] = bookings(day, exclude_pk=self.object.pk) if day else []
        context["edit_booking_date"] = day.isoformat() if day else ""
        return context

    def form_valid(self, form):
        with transaction.atomic():
            day = form.cleaned_data["scheduled_date"]
            lock_schedule_days(self.original_day, day)
            previous = RouteSchedule.objects.select_for_update().get(pk=self.object.pk)
            if previous.updated_at != form.instance.updated_at:
                form.add_error(None, "Otra persona modificó esta asignación. Abra de nuevo el registro antes de guardar.")
                return self.form_invalid(form)
            if hasattr(previous, "execution"):
                form.add_error(None, "Esta programación ya se ejecutó. Su historial está ligado al recorrido.")
                return self.form_invalid(form)
            changes = schedule_changes(
                schedule_snapshot(previous),
                schedule_snapshot(form.instance, producers=form.cleaned_data["producers"], routes=form.cleaned_data.get("routes")),
            )
            if not changes:
                messages.info(self.request, "No se detectaron cambios en la programación.")
                return redirect(self.get_success_url())
            if form.cleaned_data["status"] != RouteSchedule.Status.CANCELLED:
                errors = [
                    msg for _, msg in booking_conflicts(
                        [schedule_booking(form)], bookings(day, exclude_pk=self.object.pk)
                    )
                ]
                if errors:
                    form.add_error(None, ValidationError(errors))
                    return self.form_invalid(form)
            form.instance.updated_by = self.request.user
            response = super().form_valid(form)
            record_schedule_history(self.object, self.request.user, form.cleaned_data["change_reason"], changes=changes)
            record_event(actor=self.request.user, action=AuditEvent.Action.UPDATE, instance=self.object,
                         changes={"reason": form.cleaned_data["change_reason"], "changes": changes,
                                  "assignment_observation": self.object.assignment_observation}, request=self.request)
            for changed_day in {previous.scheduled_date, day}:
                supersede_schedule_email(changed_day)
        messages.success(self.request, "Asignación actualizada. Puede enviar el Excel actualizado desde la programación de la fecha.")
        return response

    def get_success_url(self):
        return reverse("operations:schedule_detail", kwargs={"pk": self.object.pk})


class RouteScheduleCancelView(RoleRequiredMixin, SingleObjectMixin, FormView):
    allowed_roles = EDIT_ROLES
    model = RouteSchedule
    form_class = ScheduleCancelForm
    template_name = "operations/schedule_cancel.html"
    context_object_name = "schedule"

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        return super().post(request, *args, **kwargs)

    def get_initial(self):
        return {"version": self.object.updated_at.isoformat()}

    @transaction.atomic
    def form_valid(self, form):
        lock_schedule_days(self.object.scheduled_date)
        schedule = RouteSchedule.objects.select_for_update().get(pk=self.object.pk)
        if schedule.status == RouteSchedule.Status.CANCELLED:
            messages.info(self.request, "Esta asignación ya está cancelada.")
            return redirect(day_list_url(schedule.scheduled_date))
        if schedule.updated_at != form.cleaned_data["version"] or schedule.scheduled_date != self.object.scheduled_date:
            form.add_error(None, "La asignación cambió. Vuelva a abrir la confirmación para revisar el turno actual.")
            return self.form_invalid(form)
        if hasattr(schedule, "execution"):
            form.add_error(None, "Esta asignación ya tiene un recorrido asociado.")
            return self.form_invalid(form)

        before = schedule_snapshot(schedule)
        reason = form.cleaned_data["reason"]
        schedule.status = RouteSchedule.Status.CANCELLED
        schedule.updated_by = self.request.user
        schedule.save(update_fields=["status", "updated_by", "updated_at"])
        changes = schedule_changes(before, schedule_snapshot(schedule))
        record_schedule_history(schedule, self.request.user, reason, changes=changes)
        record_event(actor=self.request.user, action=AuditEvent.Action.UPDATE, instance=schedule,
                     changes={"reason": reason, "changes": changes}, request=self.request)
        supersede_schedule_email(schedule.scheduled_date)
        messages.success(self.request, f"{schedule.get_shift_display()} cancelado. Sus recursos quedaron disponibles para otra asignación.")
        return redirect(day_list_url(schedule.scheduled_date))


class RouteScheduleDetailView(RoleRequiredMixin, DetailView):
    allowed_roles = READ_ROLES
    model = RouteSchedule
    template_name = "operations/schedule_detail.html"
    context_object_name = "schedule"

    def get_queryset(self):
        return super().get_queryset().select_related("driver", "route", "vehicle", "created_by", "updated_by").prefetch_related("producers", "history__changed_by")


class RouteSchedulePdfView(RoleRequiredMixin, DetailView):
    allowed_roles = READ_ROLES
    model = RouteSchedule

    def get(self, request, *args, **kwargs):
        schedule = self.get_object()
        response = HttpResponse(schedule_pdf(schedule), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="programacion-{schedule.scheduled_date}-{schedule.pk}.pdf"'
        return response


class RouteScheduleExcelView(RoleRequiredMixin, View):
    allowed_roles = READ_ROLES

    def get(self, request):
        day = date_for_request(request, default=True)
        if not day:
            return HttpResponseBadRequest("Seleccione una fecha de programación válida.")
        response = HttpResponse(schedule_xlsx(day, schedules_for_day(day)), content_type=XLSX_CONTENT_TYPE)
        response["Content-Disposition"] = f'attachment; filename="{schedule_filename(day)}"'
        response["Cache-Control"] = "no-store, private"
        return response


class RouteScheduleEmailView(RoleRequiredMixin, View):
    allowed_roles = EDIT_ROLES

    def post(self, request):
        form = ScheduleDayForm(request.POST)
        if not form.is_valid():
            return HttpResponseBadRequest("Seleccione una fecha de programación válida.")
        day = form.cleaned_data["date"]
        with transaction.atomic():
            lock_schedule_days(day)
            item = queue_schedule_email(day, request.user, request=request)
        if not item:
            messages.warning(request, "No hay asignaciones que enviar en esa fecha.")
        else:
            notify_result(request, item)
        return redirect(day_list_url(day))
