from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.http import JsonResponse
from django.utils import timezone
from django.db.models import Count, Q, Avg
from django.views.decorators.http import require_POST
from django.core.paginator import Paginator

import json
from datetime import date, timedelta

from .models import User, Complaint, DuplicateMapping, ComplaintTimeline, Notification
from .forms import CitizenRegistrationForm, LoginForm, ComplaintForm, ComplaintStatusUpdateForm
from ai_engine import ai_engine


# ─── Helper Decorators ────────────────────────────────────────────────────────

def admin_required(view_func):
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('/login/')
        if not request.user.is_admin_user():
            messages.error(request, "Access denied. Admin privileges required.")
            return redirect('/my-complaints/')
        return view_func(request, *args, **kwargs)
    wrapper.__name__ = view_func.__name__
    return wrapper


# ─── Authentication Views ─────────────────────────────────────────────────────

def register_view(request):
    if request.user.is_authenticated:
        return redirect('/dashboard/' if request.user.is_admin_user() else '/my-complaints/')

    if request.method == 'POST':
        form = CitizenRegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, f"Welcome, {user.first_name or user.username}! Your account has been created.")
            return redirect('/submit-complaint/')
    else:
        form = CitizenRegistrationForm()
    return render(request, 'registration/register.html', {'form': form})


def login_view(request):
    if request.user.is_authenticated:
        return redirect('/dashboard/' if request.user.is_admin_user() else '/my-complaints/')

    if request.method == 'POST':
        form = LoginForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            messages.success(request, f"Welcome back, {user.first_name or user.username}!")
            if user.is_admin_user():
                return redirect('/dashboard/')
            return redirect('/my-complaints/')
    else:
        form = LoginForm()
    return render(request, 'registration/login.html', {'form': form})


def logout_view(request):
    logout(request)
    messages.info(request, "You have been logged out successfully.")
    return redirect('/login/')


# ─── Home ─────────────────────────────────────────────────────────────────────

def home_view(request):
    stats = {
        'total': Complaint.objects.count(),
        'resolved': Complaint.objects.filter(status='resolved').count(),
        'categories': Complaint.objects.values('category').distinct().count(),
    }
    return render(request, 'grievance_portal/home.html', {
        'stats': stats,
        'ai_features_list': [
            'Category Classification',
            'Priority Scoring',
            'Duplicate Detection',
            'SLA Prediction',
            'Sentiment Analysis',
        ]
    })


# ─── Citizen Views ────────────────────────────────────────────────────────────

@login_required
def submit_complaint_view(request):
    if request.method == 'POST':
        form = ComplaintForm(request.POST, request.FILES)
        if form.is_valid():
            complaint = form.save(commit=False)
            complaint.user = request.user

            # Fetch existing non-duplicate complaints for duplicate check
            existing = Complaint.objects.filter(is_duplicate=False).exclude(user=request.user)[:50]

            # Run AI Engine
            ai_result = ai_engine.process_complaint(
                complaint.title,
                complaint.description,
                list(existing)
            )

            complaint.category = ai_result['category']
            complaint.priority_score = ai_result['priority_score']
            complaint.priority_level = ai_result['priority_level']
            complaint.sentiment_score = ai_result['sentiment_score']
            complaint.sentiment_label = ai_result['sentiment_label']
            complaint.estimated_resolution_days = ai_result['estimated_resolution_days']
            complaint.expected_resolution_date = ai_result['expected_resolution_date']
            complaint.is_duplicate = ai_result['is_duplicate']
            complaint.save()

            # Handle duplicate mapping
            if ai_result['is_duplicate'] and ai_result['master_complaint']:
                DuplicateMapping.objects.create(
                    complaint=complaint,
                    master_complaint=ai_result['master_complaint'],
                    similarity_score=ai_result['similarity_score']
                )

            # Create timeline entry
            ComplaintTimeline.objects.create(
                complaint=complaint,
                status='submitted',
                message='Complaint submitted and AI analysis completed.',
                updated_by=request.user
            )

            messages.success(request, f"Complaint submitted successfully! Reference ID: {str(complaint.id)[:8].upper()}")
            return redirect(f'/complaint/{complaint.id}/')
        else:
            messages.error(request, "Please fix the errors below.")
    else:
        form = ComplaintForm()

    return render(request, 'grievance_portal/submit_complaint.html', {'form': form})


@login_required
def my_complaints_view(request):
    complaints = Complaint.objects.filter(user=request.user)

    # Filter
    status_filter = request.GET.get('status', '')
    category_filter = request.GET.get('category', '')

    if status_filter:
        complaints = complaints.filter(status=status_filter)
    if category_filter:
        complaints = complaints.filter(category=category_filter)

    paginator = Paginator(complaints, 10)
    page = request.GET.get('page', 1)
    complaints_page = paginator.get_page(page)

    context = {
        'complaints': complaints_page,
        'status_filter': status_filter,
        'category_filter': category_filter,
        'status_choices': Complaint.STATUS_CHOICES,
        'category_choices': Complaint.CATEGORY_CHOICES,
        'unread_notifications': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'grievance_portal/my_complaints.html', context)


@login_required
def complaint_detail_view(request, pk):
    if request.user.is_admin_user():
        complaint = get_object_or_404(Complaint, id=pk)
    else:
        complaint = get_object_or_404(Complaint, id=pk, user=request.user)

    timeline = complaint.timeline.all()
    duplicate_mapping = None
    try:
        duplicate_mapping = complaint.duplicate_of
    except DuplicateMapping.DoesNotExist:
        pass

    context = {
        'complaint': complaint,
        'timeline': timeline,
        'duplicate_mapping': duplicate_mapping,
        'update_form': ComplaintStatusUpdateForm(instance=complaint) if request.user.is_admin_user() else None,
    }
    return render(request, 'grievance_portal/complaint_detail.html', context)


# ─── AI Prediction API ────────────────────────────────────────────────────────

@login_required
def predict_complaint_api(request):
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            title = data.get('title', '')
            description = data.get('description', '')

            if not title or not description:
                return JsonResponse({'error': 'Title and description required'}, status=400)

            result = ai_engine.process_complaint(title, description, [])

            return JsonResponse({
                'category': result['category'],
                'priority_score': result['priority_score'],
                'priority_level': result['priority_level'],
                'sentiment_label': result['sentiment_label'],
                'estimated_resolution_days': result['estimated_resolution_days'],
            })
        except json.JSONDecodeError:
            return JsonResponse({'error': 'Invalid JSON'}, status=400)
    return JsonResponse({'error': 'POST required'}, status=405)


# ─── Admin Dashboard Views ────────────────────────────────────────────────────

@admin_required
def admin_dashboard_view(request):
    total = Complaint.objects.count()
    resolved = Complaint.objects.filter(status='resolved').count()
    pending = Complaint.objects.filter(status__in=['submitted', 'under_review']).count()
    in_progress = Complaint.objects.filter(status='in_progress').count()
    duplicates = Complaint.objects.filter(is_duplicate=True).count()

    # Category distribution
    cat_data = list(Complaint.objects.values('category').annotate(count=Count('id')).order_by('-count'))

    # Priority distribution
    priority_data = list(Complaint.objects.values('priority_level').annotate(count=Count('id')))

    # Recent complaints
    recent = Complaint.objects.select_related('user').order_by('-created_at')[:10]

    # Weekly trend (last 7 days)
    weekly_data = []
    for i in range(6, -1, -1):
        day = date.today() - timedelta(days=i)
        count = Complaint.objects.filter(created_at__date=day).count()
        weekly_data.append({'date': day.strftime('%b %d'), 'count': count})

    # Map data
    map_complaints = Complaint.objects.filter(
        latitude__isnull=False, longitude__isnull=False
    ).values('id', 'title', 'latitude', 'longitude', 'category', 'priority_level', 'status')[:100]

    # Status distribution for chart
    status_data = list(Complaint.objects.values('status').annotate(count=Count('id')))

    context = {
        'total': total,
        'resolved': resolved,
        'pending': pending,
        'in_progress': in_progress,
        'duplicates': duplicates,
        'resolution_rate': round((resolved / total * 100) if total > 0 else 0, 1),
        'cat_data_json': json.dumps(cat_data),
        'priority_data_json': json.dumps(priority_data),
        'weekly_data_json': json.dumps(weekly_data),
        'status_data_json': json.dumps(status_data),
        'recent_complaints': recent,
        'map_complaints_json': json.dumps(list(map_complaints), default=str),
    }
    return render(request, 'admin_panel/dashboard.html', context)


@admin_required
def admin_complaints_view(request):
    complaints = Complaint.objects.select_related('user').all()

    # Filters
    status_filter = request.GET.get('status', '')
    category_filter = request.GET.get('category', '')
    priority_filter = request.GET.get('priority', '')
    search = request.GET.get('search', '')

    if status_filter:
        complaints = complaints.filter(status=status_filter)
    if category_filter:
        complaints = complaints.filter(category=category_filter)
    if priority_filter:
        complaints = complaints.filter(priority_level=priority_filter)
    if search:
        complaints = complaints.filter(
            Q(title__icontains=search) | Q(description__icontains=search) |
            Q(user__username__icontains=search)
        )

    paginator = Paginator(complaints, 15)
    page = request.GET.get('page', 1)
    complaints_page = paginator.get_page(page)

    context = {
        'complaints': complaints_page,
        'status_filter': status_filter,
        'category_filter': category_filter,
        'priority_filter': priority_filter,
        'search': search,
        'status_choices': Complaint.STATUS_CHOICES,
        'category_choices': Complaint.CATEGORY_CHOICES,
        'priority_choices': Complaint.PRIORITY_LEVELS,
        'total_count': complaints.count(),
    }
    return render(request, 'admin_panel/complaints.html', context)


@admin_required
def admin_update_complaint_view(request, pk):
    complaint = get_object_or_404(Complaint, id=pk)

    if request.method == 'POST':
        form = ComplaintStatusUpdateForm(request.POST, instance=complaint)
        if form.is_valid():
            old_status = complaint.status
            updated = form.save(commit=False)

            if updated.status == 'resolved' and not complaint.resolved_at:
                updated.resolved_at = timezone.now()

            updated.save()

            # Add timeline entry
            ComplaintTimeline.objects.create(
                complaint=updated,
                status=updated.status,
                message=f"Status updated from '{old_status}' to '{updated.status}'. {updated.admin_remarks}",
                updated_by=request.user
            )

            # Notify citizen
            Notification.objects.create(
                user=complaint.user,
                complaint=complaint,
                title=f"Complaint Update: {complaint.title[:50]}",
                message=f"Your complaint status has been updated to: {updated.get_status_display()}"
            )

            messages.success(request, "Complaint updated successfully.")
            return redirect(f'/complaint/{pk}/')

    return redirect(f'/complaint/{pk}/')


@admin_required
def admin_duplicates_view(request):
    duplicates = DuplicateMapping.objects.select_related(
        'complaint', 'complaint__user', 'master_complaint', 'master_complaint__user'
    ).all()

    # Group by master complaint
    clusters = {}
    for dup in duplicates:
        master_id = str(dup.master_complaint.id)
        if master_id not in clusters:
            clusters[master_id] = {
                'master': dup.master_complaint,
                'duplicates': []
            }
        clusters[master_id]['duplicates'].append(dup)

    context = {
        'clusters': list(clusters.values()),
        'total_duplicates': duplicates.count(),
    }
    return render(request, 'admin_panel/duplicates.html', context)


@admin_required
def admin_analytics_view(request):
    # SLA analytics
    resolved = Complaint.objects.filter(status='resolved', resolved_at__isnull=False)
    avg_resolution = None
    if resolved.exists():
        total_days = sum(
            (c.resolved_at.date() - c.created_at.date()).days
            for c in resolved
        )
        avg_resolution = round(total_days / resolved.count(), 1)

    # Category avg resolution time
    cat_stats = []
    for cat, _ in Complaint.CATEGORY_CHOICES:
        cat_resolved = Complaint.objects.filter(category=cat, status='resolved', resolved_at__isnull=False)
        if cat_resolved.exists():
            avg = sum((c.resolved_at.date() - c.created_at.date()).days for c in cat_resolved) / cat_resolved.count()
            cat_stats.append({'category': cat, 'avg_days': round(avg, 1), 'count': cat_resolved.count()})

    context = {
        'avg_resolution': avg_resolution,
        'cat_stats': cat_stats,
        'total_resolved': resolved.count(),
        'total_pending': Complaint.objects.filter(status__in=['submitted', 'under_review']).count(),
    }
    return render(request, 'admin_panel/analytics.html', context)


# ─── Notifications ────────────────────────────────────────────────────────────

@login_required
def notifications_view(request):
    notifications = Notification.objects.filter(user=request.user)
    notifications.filter(is_read=False).update(is_read=True)
    return render(request, 'grievance_portal/notifications.html', {
        'notifications': notifications
    })