
import csv
import io
import json
import tempfile
import zipfile
from datetime import datetime
from werkzeug.utils import secure_filename


from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, make_response
from flask_login import login_required, current_user
from functools import wraps
from app import db
from models import User, Division, Contestant, Category, Round, RoundCategory, RoundParticipation, Judge, Score, AuditLog, SystemSettings
from werkzeug.security import generate_password_hash
from utils import export_to_pdf, export_to_csv, calculate_round_results, advance_contestants
import json
from datetime import datetime

admin_bp = Blueprint('admin', __name__)

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != 'admin':
            flash('Admin access required.', 'error')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated_function

@admin_bp.route('/dashboard')
@login_required
@admin_required
def dashboard():
    # Get current statistics
    total_contestants = Contestant.query.filter_by(is_active=True).count()
    total_judges = User.query.filter_by(role='judge', is_active=True).count()
    active_rounds = Round.query.filter_by(is_active=True).count()
    
    # Get recent activity
    recent_scores = Score.query.filter_by(is_submitted=True).order_by(Score.submitted_at.desc()).limit(10).all()
    
    # Get pageant settings
    pageant_name = SystemSettings.get_setting('pageant_name', 'Beauty Pageant Competition')
    pageant_year = SystemSettings.get_setting('pageant_year', '2024')
    pageant_logo = SystemSettings.get_setting('pageant_logo', '')
    header_image = SystemSettings.get_setting('header_image', '')
    
    return render_template('admin/dashboard.html',
                         total_contestants=total_contestants,
                         total_judges=total_judges,
                         active_rounds=active_rounds,
                         recent_scores=recent_scores,
                         pageant_name=pageant_name,
                         pageant_year=pageant_year,
                         pageant_logo=pageant_logo,
                         header_image=header_image)

@admin_bp.route('/divisions')
@login_required
@admin_required
def divisions():
    divisions = Division.query.order_by(Division.name).all()
    return render_template('admin/divisions.html', divisions=divisions)

@admin_bp.route('/divisions/create', methods=['POST'])
@login_required
@admin_required
def create_division():
    name = request.form.get('name')
    description = request.form.get('description', '')
    
    if not name:
        flash('Division name is required.', 'error')
        return redirect(url_for('admin.divisions'))
    
    # Check if division already exists
    if Division.query.filter_by(name=name).first():
        flash('Division with this name already exists.', 'error')
        return redirect(url_for('admin.divisions'))
    
    division = Division(name=name, description=description)
    db.session.add(division)
    db.session.commit()
    
    flash(f'Division "{name}" created successfully.', 'success')
    return redirect(url_for('admin.divisions'))

@admin_bp.route('/contestants')
@login_required
@admin_required
def contestants():
    division_id = request.args.get('division_id', type=int)
    divisions = Division.query.filter_by(is_active=True).order_by(Division.name).all()
    
    if division_id:
        contestants = Contestant.query.filter_by(division_id=division_id, is_active=True).order_by(Contestant.number).all()
        selected_division = Division.query.get(division_id)
    else:
        contestants = Contestant.query.filter_by(is_active=True).order_by(Contestant.division_id, Contestant.number).all()
        selected_division = None
    
    return render_template('admin/contestants.html', 
                         contestants=contestants, 
                         divisions=divisions,
                         selected_division=selected_division)

@admin_bp.route('/contestants/create', methods=['POST'])
@login_required
@admin_required
def create_contestant():
    name = request.form.get('name')
    division_id = request.form.get('division_id', type=int)
    photo_url = request.form.get('photo_url', '')
    
    if not name or not division_id:
        flash('Name and division are required.', 'error')
        return redirect(url_for('admin.contestants'))
    
    # Get next contestant number for this division
    last_contestant = Contestant.query.filter_by(division_id=division_id).order_by(Contestant.number.desc()).first()
    next_number = (last_contestant.number + 1) if last_contestant else 1
    
    contestant = Contestant(
        name=name,
        division_id=division_id,
        number=next_number,
        photo_url=photo_url if photo_url else None
    )
    
    db.session.add(contestant)
    db.session.commit()
    
    flash(f'Contestant "{name}" added as #{next_number}.', 'success')
    return redirect(url_for('admin.contestants', division_id=division_id))

@admin_bp.route('/categories')
@login_required
@admin_required
def categories():
    categories = Category.query.filter_by(is_active=True).order_by(Category.order, Category.name).all()
    return render_template('admin/categories.html', categories=categories)

@admin_bp.route('/categories/create', methods=['POST'])
@login_required
@admin_required
def create_category():
    name = request.form.get('name')
    description = request.form.get('description', '')
    weight = request.form.get('weight', 1.0, type=float)
    criteria = request.form.get('criteria', '')
    
    if not name:
        flash('Category name is required.', 'error')
        return redirect(url_for('admin.categories'))
    
    # Get next order number
    last_category = Category.query.order_by(Category.order.desc()).first()
    next_order = (last_category.order + 1) if last_category else 1
    
    category = Category(
        name=name,
        description=description,
        weight=weight / 100.0,  # Convert percentage to decimal
        criteria=criteria,
        order=next_order
    )
    
    db.session.add(category)
    db.session.commit()
    
    flash(f'Category "{name}" created successfully.', 'success')
    return redirect(url_for('admin.categories'))

@admin_bp.route('/rounds')
@login_required
@admin_required
def rounds():
    rounds = Round.query.order_by(Round.round_number).all()
    categories = Category.query.filter_by(is_active=True).order_by(Category.order).all()
    return render_template('admin/rounds.html', rounds=rounds, categories=categories)

@admin_bp.route('/rounds/create', methods=['POST'])
@login_required
@admin_required
def create_round():
    name = request.form.get('name')
    description = request.form.get('description', '')
    top_n_advance = request.form.get('top_n_advance', type=int)
    category_ids = request.form.getlist('category_ids', type=int)
    
    if not name:
        flash('Round name is required.', 'error')
        return redirect(url_for('admin.rounds'))
    
    # Get next round number
    last_round = Round.query.order_by(Round.round_number.desc()).first()
    next_number = (last_round.round_number + 1) if last_round else 1
    
    round_obj = Round(
        name=name,
        description=description,
        round_number=next_number,
        top_n_advance=top_n_advance
    )
    
    db.session.add(round_obj)
    db.session.commit()
    
    # Add categories to round
    for category_id in category_ids:
        round_category = RoundCategory(round_id=round_obj.id, category_id=category_id)
        db.session.add(round_category)
    
    db.session.commit()
    
    flash(f'Round "{name}" created successfully.', 'success')
    return redirect(url_for('admin.rounds'))

@admin_bp.route('/rounds/<int:round_id>/activate', methods=['POST'])
@login_required
@admin_required
def activate_round(round_id):
    round_obj = Round.query.get_or_404(round_id)
    round_obj.is_active = True
    
    # Add all active contestants to this round if it's the first round
    if round_obj.round_number == 1:
        contestants = Contestant.query.filter_by(is_active=True).all()
        for contestant in contestants:
            participation = RoundParticipation(
                round_id=round_obj.id,
                contestant_id=contestant.id,
                advanced_from_previous=True
            )
            db.session.add(participation)
    
    db.session.commit()
    
    flash(f'Round "{round_obj.name}" activated successfully.', 'success')
    return redirect(url_for('admin.rounds'))

@admin_bp.route('/rounds/<int:round_id>/lock', methods=['POST'])
@login_required
@admin_required
def lock_round(round_id):
    round_obj = Round.query.get_or_404(round_id)
    round_obj.is_locked = True
    
    # Lock all round categories
    for round_category in round_obj.round_categories:
        round_category.is_locked = True
    
    db.session.commit()
    
    flash(f'Round "{round_obj.name}" locked successfully.', 'success')
    return redirect(url_for('admin.rounds'))

@admin_bp.route('/rounds/<int:round_id>/complete', methods=['POST'])
@login_required
@admin_required
def complete_round(round_id):
    round_obj = Round.query.get_or_404(round_id)
    
    # Calculate results
    calculate_round_results(round_id)
    
    # Advance contestants if specified
    if round_obj.top_n_advance:
        advance_contestants(round_id, round_obj.top_n_advance)
    
    round_obj.is_completed = True
    round_obj.is_locked = True
    db.session.commit()
    
    flash(f'Round "{round_obj.name}" completed successfully.', 'success')
    return redirect(url_for('admin.rounds'))

@admin_bp.route('/rounds/<int:round_id>/edit', methods=['POST'])
@login_required
@admin_required
def edit_round(round_id):
    round_obj = Round.query.get_or_404(round_id)
    
    # Don't allow editing of active or completed rounds
    if round_obj.is_active or round_obj.is_completed:
        flash('Cannot edit active or completed rounds.', 'error')
        return redirect(url_for('admin.rounds'))
    
    name = request.form.get('name')
    description = request.form.get('description', '')
    top_n_advance = request.form.get('top_n_advance', type=int)
    category_ids = request.form.getlist('category_ids', type=int)
    
    if not name:
        flash('Round name is required.', 'error')
        return redirect(url_for('admin.rounds'))
    
    round_obj.name = name
    round_obj.description = description
    round_obj.top_n_advance = top_n_advance
    
    # Update round categories
    # Remove existing round categories
    RoundCategory.query.filter_by(round_id=round_id).delete()
    
    # Add new categories
    for category_id in category_ids:
        round_category = RoundCategory(round_id=round_obj.id, category_id=category_id)
        db.session.add(round_category)
    
    db.session.commit()
    flash(f'Round "{name}" updated successfully.', 'success')
    return redirect(url_for('admin.rounds'))

@admin_bp.route('/rounds/<int:round_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_round(round_id):
    round_obj = Round.query.get_or_404(round_id)
    
    # Don't allow deletion of rounds with scores
    has_scores = Score.query.join(RoundCategory).filter(RoundCategory.round_id == round_id).first()
    if has_scores:
        flash('Cannot delete round that has submitted scores.', 'error')
        return redirect(url_for('admin.rounds'))
    
    # Delete round categories first
    RoundCategory.query.filter_by(round_id=round_id).delete()
    
    # Delete round participations
    RoundParticipation.query.filter_by(round_id=round_id).delete()
    
    # Delete the round
    db.session.delete(round_obj)
    db.session.commit()
    
    flash(f'Round "{round_obj.name}" deleted successfully.', 'success')
    return redirect(url_for('admin.rounds'))

@admin_bp.route('/judges')
@login_required
@admin_required
def judges():
    judges = User.query.filter_by(role='judge').order_by(User.username).all()
    return render_template('admin/judges.html', judges=judges)

@admin_bp.route('/judges/create', methods=['POST'])
@login_required
@admin_required
def create_judge():
    username = request.form.get('username')
    email = request.form.get('email')
    password = request.form.get('password')
    first_name = request.form.get('first_name', '')
    last_name = request.form.get('last_name', '')
    
    if not username or not email or not password:
        flash('Username, email, and password are required.', 'error')
        return redirect(url_for('admin.judges'))
    
    # Check if user already exists
    if User.query.filter_by(username=username).first():
        flash('Username already exists.', 'error')
        return redirect(url_for('admin.judges'))
    
    if User.query.filter_by(email=email).first():
        flash('Email already exists.', 'error')
        return redirect(url_for('admin.judges'))
    
    user = User(
        username=username,
        email=email,
        password_hash=generate_password_hash(password),
        role='judge'
    )
    
    db.session.add(user)
    db.session.commit()
    
    # Create judge profile
    if first_name or last_name:
        judge_profile = Judge(
            user_id=user.id,
            first_name=first_name,
            last_name=last_name
        )
        db.session.add(judge_profile)
        db.session.commit()
    
    flash(f'Judge "{username}" created successfully.', 'success')
    return redirect(url_for('admin.judges'))

@admin_bp.route('/results')
@login_required
@admin_required
def results():
    round_id = request.args.get('round_id', type=int)
    division_id = request.args.get('division_id', type=int)
    
    rounds = Round.query.order_by(Round.round_number).all()
    divisions = Division.query.filter_by(is_active=True).order_by(Division.name).all()
    
    results = []
    overall_winners = []
    division_rankings = {}
    category_division_rankings = {}
    
    if round_id:
        selected_round = Round.query.get(round_id)
        
        # Get overall results for the round
        participations = RoundParticipation.query.filter_by(round_id=round_id).join(Contestant).order_by(RoundParticipation.rank).all()
        
        if division_id:
            participations = [p for p in participations if p.contestant.division_id == division_id]
        
        results = participations
        
        # Calculate overall winners (top 3 across all divisions)
        if participations:
            overall_winners = participations[:3]
        
        # Calculate division rankings (ranking within each division)
        all_participations = RoundParticipation.query.filter_by(round_id=round_id).join(Contestant).all()
        
        # Group by division and rank within division by total score
        division_data = {}
        for participation in all_participations:
            div_id = participation.contestant.division_id
            div_name = participation.contestant.division.name
            if div_id not in division_data:
                division_data[div_id] = {
                    'name': div_name,
                    'contestants': []
                }
            division_data[div_id]['contestants'].append(participation)
        
        # Sort contestants within each division by total score and assign division rank
        for div_id, div_data in division_data.items():
            div_data['contestants'].sort(key=lambda x: x.total_score or 0, reverse=True)
            for idx, contestant in enumerate(div_data['contestants']):
                contestant.division_rank = idx + 1
            
            # Store in division_rankings for template
            division_rankings[div_id] = {
                'name': div_data['name'],
                'contestants': div_data['contestants']
            }
        
        # Calculate category rankings per division
        if selected_round:
            round_categories = RoundCategory.query.filter_by(round_id=round_id).join(Category).order_by(Category.order).all()
            
            for rc in round_categories:
                category_division_rankings[rc.category.id] = {
                    'category': rc.category,
                    'divisions': {}
                }
                
                # Group by division for this category
                for div_id, div_data in division_data.items():
                    division_scores = []
                    
                    for participation in div_data['contestants']:
                        # Get scores for this category from this contestant
                        contestant_scores = Score.query.filter_by(
                            contestant_id=participation.contestant_id,
                            round_category_id=rc.id,
                            is_submitted=True
                        ).all()
                        
                        if contestant_scores:
                            avg_score = sum(s.raw_score for s in contestant_scores) / len(contestant_scores)
                            division_scores.append({
                                'participation': participation,
                                'score': avg_score
                            })
                    
                    # Sort scores within each division for this category
                    division_scores.sort(key=lambda x: x['score'], reverse=True)
                    
                    # Assign category rank within division
                    for idx, score_data in enumerate(division_scores):
                        score_data['category_rank'] = idx + 1
                    
                    if division_scores:
                        category_division_rankings[rc.category.id]['divisions'][div_id] = {
                            'name': div_data['name'],
                            'scores': division_scores
                        }
    
    # Get scoring method setting
    scoring_method = SystemSettings.get_setting('scoring_method', 'average_score')
    
    return render_template('admin/results.html', 
                         rounds=rounds, 
                         divisions=divisions,
                         results=results,
                         overall_winners=overall_winners,
                         division_rankings=division_rankings,
                         category_division_rankings=category_division_rankings,
                         selected_round_id=round_id,
                         selected_division_id=division_id,
                         scoring_method=scoring_method)

@admin_bp.route('/results/export/pdf')
@login_required
@admin_required
def export_results_pdf():
    round_id = request.args.get('round_id', type=int)
    division_id = request.args.get('division_id', type=int)
    
    if not round_id:
        flash('Please select a round to export.', 'error')
        return redirect(url_for('admin.results'))
    
    pdf_content = export_to_pdf(round_id, division_id)
    
    response = make_response(pdf_content)
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = f'attachment; filename=results_round_{round_id}.pdf'
    
    return response

@admin_bp.route('/results/export/csv')
@login_required
@admin_required
def export_results_csv():
    round_id = request.args.get('round_id', type=int)
    division_id = request.args.get('division_id', type=int)
    
    if not round_id:
        flash('Please select a round to export.', 'error')
        return redirect(url_for('admin.results'))
    
    csv_content = export_to_csv(round_id, division_id)
    
    response = make_response(csv_content)
    response.headers['Content-Type'] = 'text/csv'
    response.headers['Content-Disposition'] = f'attachment; filename=results_round_{round_id}.csv'
    
    return response

# Judge Management Routes
@admin_bp.route('/judges/<int:judge_id>/toggle', methods=['POST'])
@login_required
@admin_required
def toggle_judge(judge_id):
    judge = User.query.get_or_404(judge_id)
    if judge.role != 'judge':
        flash('Invalid judge ID.', 'error')
        return redirect(url_for('admin.judges'))
    
    judge.is_active = not judge.is_active
    db.session.commit()
    
    status = 'activated' if judge.is_active else 'deactivated'
    flash(f'Judge "{judge.username}" has been {status}.', 'success')
    return redirect(url_for('admin.judges'))

@admin_bp.route('/judges/<int:judge_id>/reset_password', methods=['POST'])
@login_required
@admin_required
def reset_judge_password(judge_id):
    judge = User.query.get_or_404(judge_id)
    if judge.role != 'judge':
        flash('Invalid judge ID.', 'error')
        return redirect(url_for('admin.judges'))
    
    new_password = request.form.get('new_password')
    if not new_password:
        flash('New password is required.', 'error')
        return redirect(url_for('admin.judges'))
    
    judge.password_hash = generate_password_hash(new_password)
    db.session.commit()
    
    flash(f'Password reset for judge "{judge.username}".', 'success')
    return redirect(url_for('admin.judges'))

@admin_bp.route('/judges/<int:judge_id>/edit', methods=['POST'])
@login_required
@admin_required
def edit_judge(judge_id):
    judge = User.query.get_or_404(judge_id)
    if judge.role != 'judge':
        flash('Invalid judge ID.', 'error')
        return redirect(url_for('admin.judges'))
    
    first_name = request.form.get('first_name', '')
    last_name = request.form.get('last_name', '')
    email = request.form.get('email')
    
    if not email:
        flash('Email is required.', 'error')
        return redirect(url_for('admin.judges'))
    
    # Check if email is already taken by another user
    existing_user = User.query.filter_by(email=email).first()
    if existing_user and existing_user.id != judge.id:
        flash('Email already exists.', 'error')
        return redirect(url_for('admin.judges'))
    
    judge.email = email
    
    # Update or create judge profile
    if judge.judge_profile:
        judge.judge_profile.first_name = first_name
        judge.judge_profile.last_name = last_name
    else:
        judge_profile = Judge(
            user_id=judge.id,
            first_name=first_name,
            last_name=last_name
        )
        db.session.add(judge_profile)
    
    db.session.commit()
    flash(f'Judge "{judge.username}" updated successfully.', 'success')
    return redirect(url_for('admin.judges'))

# Category Management Routes
@admin_bp.route('/categories/<int:category_id>/edit', methods=['POST'])
@login_required
@admin_required
def edit_category(category_id):
    category = Category.query.get_or_404(category_id)
    
    name = request.form.get('name')
    description = request.form.get('description', '')
    weight = request.form.get('weight', 1.0, type=float)
    criteria = request.form.get('criteria', '')
    
    if not name:
        flash('Category name is required.', 'error')
        return redirect(url_for('admin.categories'))
    
    category.name = name
    category.description = description
    category.weight = weight / 100.0  # Convert percentage to decimal
    category.criteria = criteria
    
    db.session.commit()
    flash(f'Category "{name}" updated successfully.', 'success')
    return redirect(url_for('admin.categories'))

@admin_bp.route('/categories/<int:category_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_category(category_id):
    category = Category.query.get_or_404(category_id)
    
    # Check if category is being used in any rounds
    round_categories = RoundCategory.query.filter_by(category_id=category_id).first()
    if round_categories:
        flash('Cannot delete category that is being used in rounds.', 'error')
        return redirect(url_for('admin.categories'))
    
    category.is_active = False
    db.session.commit()
    flash(f'Category "{category.name}" deleted successfully.', 'success')
    return redirect(url_for('admin.categories'))

@admin_bp.route('/categories/<int:category_id>/move_up', methods=['POST'])
@login_required
@admin_required
def move_category_up(category_id):
    category = Category.query.get_or_404(category_id)
    
    # Find the category with the next lower order
    prev_category = Category.query.filter(
        Category.order < category.order,
        Category.is_active == True
    ).order_by(Category.order.desc()).first()
    
    if prev_category:
        # Swap orders
        category.order, prev_category.order = prev_category.order, category.order
        db.session.commit()
        flash(f'Category "{category.name}" moved up.', 'success')
    else:
        flash('Category is already at the top.', 'info')
    
    return redirect(url_for('admin.categories'))

@admin_bp.route('/categories/<int:category_id>/move_down', methods=['POST'])
@login_required
@admin_required
def move_category_down(category_id):
    category = Category.query.get_or_404(category_id)
    
    # Find the category with the next higher order
    next_category = Category.query.filter(
        Category.order > category.order,
        Category.is_active == True
    ).order_by(Category.order.asc()).first()
    
    if next_category:
        # Swap orders
        category.order, next_category.order = next_category.order, category.order
        db.session.commit()
        flash(f'Category "{category.name}" moved down.', 'success')
    else:
        flash('Category is already at the bottom.', 'info')
    
    return redirect(url_for('admin.categories'))

# Contestant Management Routes
@admin_bp.route('/contestants/<int:contestant_id>/edit', methods=['POST'])
@login_required
@admin_required
def edit_contestant(contestant_id):
    contestant = Contestant.query.get_or_404(contestant_id)
    
    name = request.form.get('name')
    photo_url = request.form.get('photo_url', '')
    
    if not name:
        flash('Contestant name is required.', 'error')
        return redirect(url_for('admin.contestants'))
    
    contestant.name = name
    contestant.photo_url = photo_url if photo_url else None
    
    db.session.commit()
    flash(f'Contestant "{name}" updated successfully.', 'success')
    return redirect(url_for('admin.contestants'))

@admin_bp.route('/contestants/<int:contestant_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_contestant(contestant_id):
    contestant = Contestant.query.get_or_404(contestant_id)
    
    # Check if contestant has scores
    has_scores = Score.query.filter_by(contestant_id=contestant_id).first()
    if has_scores:
        flash('Cannot delete contestant who has submitted scores. Deactivate instead.', 'error')
        return redirect(url_for('admin.contestants'))
    
    contestant.is_active = False
    db.session.commit()
    flash(f'Contestant "{contestant.name}" deleted successfully.', 'success')
    return redirect(url_for('admin.contestants'))



# Settings Management Routes
@admin_bp.route('/settings')
@login_required
@admin_required
def settings():
    settings = SystemSettings.query.order_by(SystemSettings.key).all()
    
    # Get current scoring settings
    min_score = SystemSettings.get_setting('min_score', 0)
    max_score = SystemSettings.get_setting('max_score', 100)
    scoring_method = SystemSettings.get_setting('scoring_method', 'average_score')
    round_scoring = SystemSettings.get_setting('round_scoring', 'reset')
    
    return render_template('admin/settings.html', 
                         settings=settings,
                         min_score=min_score,
                         max_score=max_score,
                         scoring_method=scoring_method,
                         round_scoring=round_scoring)

@admin_bp.route('/settings/create', methods=['POST'])
@login_required
@admin_required
def create_setting():
    key = request.form.get('key')
    value = request.form.get('value')
    description = request.form.get('description', '')
    setting_type = request.form.get('setting_type', 'text')
    is_public = request.form.get('is_public') == 'on'
    
    if not key:
        flash('Setting key is required.', 'error')
        return redirect(url_for('admin.settings'))
    
    if SystemSettings.query.filter_by(key=key).first():
        flash('Setting with this key already exists.', 'error')
        return redirect(url_for('admin.settings'))
    
    SystemSettings.set_setting(key, value, description, setting_type, is_public)
    flash(f'Setting "{key}" created successfully.', 'success')
    return redirect(url_for('admin.settings'))

@admin_bp.route('/settings/<int:setting_id>/edit', methods=['POST'])
@login_required
@admin_required
def edit_setting(setting_id):
    setting = SystemSettings.query.get_or_404(setting_id)
    
    value = request.form.get('value')
    description = request.form.get('description', '')
    is_public = request.form.get('is_public') == 'on'
    
    setting.value = value
    setting.description = description
    setting.is_public = is_public
    setting.updated_at = datetime.utcnow()
    
    db.session.commit()
    flash(f'Setting "{setting.key}" updated successfully.', 'success')
    return redirect(url_for('admin.settings'))

@admin_bp.route('/settings/<int:setting_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_setting(setting_id):
    setting = SystemSettings.query.get_or_404(setting_id)
    db.session.delete(setting)
    db.session.commit()
    flash(f'Setting "{setting.key}" deleted successfully.', 'success')
    return redirect(url_for('admin.settings'))

@admin_bp.route('/settings/pageant', methods=['POST'])
@login_required
@admin_required
def update_pageant_settings():
    pageant_name = request.form.get('pageant_name')
    pageant_year = request.form.get('pageant_year')
    pageant_logo = request.form.get('pageant_logo', '')
    header_image = request.form.get('header_image', '')
    
    if not pageant_name or not pageant_year:
        flash('Pageant name and year are required.', 'error')
        return redirect(url_for('admin.settings'))
    
    # Update pageant settings
    SystemSettings.set_setting('pageant_name', pageant_name, 'Name of the pageant event', 'text', True)
    SystemSettings.set_setting('pageant_year', pageant_year, 'Year of the pageant', 'text', True)
    SystemSettings.set_setting('pageant_logo', pageant_logo, 'URL to pageant logo', 'text', True)
    SystemSettings.set_setting('header_image', header_image, 'URL to header background image', 'text', True)
    
    flash('Pageant branding updated successfully.', 'success')
    return redirect(url_for('admin.settings'))

@admin_bp.route('/settings/scoring', methods=['POST'])
@login_required
@admin_required
def update_scoring_settings():
    min_score = request.form.get('min_score', type=float)
    max_score = request.form.get('max_score', type=float)
    scoring_method = request.form.get('scoring_method')
    round_scoring = request.form.get('round_scoring')
    
    if min_score is None or max_score is None:
        flash('Score range values are required.', 'error')
        return redirect(url_for('admin.settings'))
    
    if min_score >= max_score:
        flash('Minimum score must be less than maximum score.', 'error')
        return redirect(url_for('admin.settings'))
    
    # Update scoring settings
    SystemSettings.set_setting('min_score', str(min_score), 'Minimum score value', 'number', False)
    SystemSettings.set_setting('max_score', str(max_score), 'Maximum score value', 'number', False)
    SystemSettings.set_setting('scoring_method', scoring_method, 'Method used for calculating final scores', 'text', False)
    SystemSettings.set_setting('round_scoring', round_scoring, 'How scores are handled between rounds', 'text', False)
    
    flash('Scoring settings updated successfully.', 'success')
    return redirect(url_for('admin.settings'))

# Database Management Routes
@admin_bp.route('/database')
@login_required
@admin_required
def database_management():
    # Get database statistics
    stats = {
        'users': User.query.count(),
        'divisions': Division.query.count(),
        'contestants': Contestant.query.count(),
        'categories': Category.query.count(),
        'rounds': Round.query.count(),
        'judges': Judge.query.count(),
        'scores': Score.query.count(),
        'audit_logs': AuditLog.query.count(),
        'settings': SystemSettings.query.count()
    }
    return render_template('admin/database.html', stats=stats)

@admin_bp.route('/database/initialize', methods=['POST'])
@login_required
@admin_required
def initialize_database():
    try:
        # Create all tables
        db.create_all()
        
        # Create default settings if they don't exist
        default_settings = [
            ('pageant_name', 'Beauty Pageant Competition', 'Name of the pageant event', 'text', True),
            ('pageant_year', '2024', 'Year of the pageant', 'text', True),
            ('scoring_system', 'weighted', 'Scoring system type (weighted/simple)', 'text', False),
            ('max_score', '100', 'Maximum score per category', 'number', False),
            ('min_score', '0', 'Minimum score per category', 'number', False),
            ('enable_photos', 'true', 'Enable contestant photos', 'boolean', False),
            ('backup_enabled', 'true', 'Enable automatic backups', 'boolean', False),
            ('results_public', 'false', 'Make results publicly viewable', 'boolean', False),
            ('min_score', '0', 'Minimum score value allowed', 'number', False),
            ('max_score', '100', 'Maximum score value allowed', 'number', False),
            ('scoring_method', 'average_score', 'Method for calculating final scores (average_score, average_rank, total_score)', 'text', False),
            ('round_scoring', 'reset', 'How scores are handled between rounds (reset, accumulate)', 'text', False),
        ]
        
        for key, value, description, setting_type, is_public in default_settings:
            if not SystemSettings.query.filter_by(key=key).first():
                SystemSettings.set_setting(key, value, description, setting_type, is_public)
        
        # Create default categories if none exist
        if Category.query.count() == 0:
            default_categories = [
                ('Evening Gown', 'Elegance and poise in evening wear', 25.0, 1),
                ('Swimwear', 'Physical fitness and confidence', 25.0, 2),
                ('Talent', 'Individual talent performance', 25.0, 3),
                ('Interview', 'Communication and personality', 25.0, 4),
            ]
            
            for name, description, weight, order in default_categories:
                category = Category(
                    name=name,
                    description=description,
                    weight=weight / 100.0,
                    order=order
                )
                db.session.add(category)
        
        db.session.commit()
        flash('Database initialized successfully with default settings and categories.', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Database initialization failed: {str(e)}', 'error')
    
    return redirect(url_for('admin.database_management'))

@admin_bp.route('/database/export')
@login_required
@admin_required
def export_database():
    try:
        # Create a temporary file for the export
        temp_file = tempfile.NamedTemporaryFile(mode='w+b', suffix='.zip', delete=False)
        
        with zipfile.ZipFile(temp_file.name, 'w', zipfile.ZIP_DEFLATED) as zipf:
            # Export each table as CSV in dependency order
            tables = [
                ('settings', SystemSettings.query.all()),
                ('users', User.query.all()),
                ('divisions', Division.query.all()),
                ('categories', Category.query.all()),
                ('contestants', Contestant.query.all()),
                ('judges', Judge.query.all()),
                ('rounds', Round.query.all()),
                ('round_categories', RoundCategory.query.all()),
                ('round_participations', RoundParticipation.query.all()),
                ('scores', Score.query.all()),
                ('audit_logs', AuditLog.query.all()),
            ]
            
            for table_name, records in tables:
                # Create CSV content even if no records
                output = io.StringIO()
                writer = csv.writer(output)
                
                if records:
                    # Write headers
                    headers = [column.name for column in records[0].__table__.columns]
                    writer.writerow(headers)
                    
                    # Write data
                    for record in records:
                        row = []
                        for column in record.__table__.columns:
                            value = getattr(record, column.name)
                            if isinstance(value, datetime):
                                value = value.isoformat() if value else None
                            elif value is None:
                                value = ''
                            row.append(value)
                        writer.writerow(row)
                else:
                    # Write headers only for empty tables
                    if table_name == 'settings':
                        writer.writerow(['id', 'key', 'value', 'description', 'setting_type', 'is_public', 'created_at', 'updated_at'])
                    elif table_name == 'users':
                        writer.writerow(['id', 'username', 'email', 'password_hash', 'role', 'is_active', 'created_at'])
                    elif table_name == 'divisions':
                        writer.writerow(['id', 'name', 'description', 'is_active', 'created_at'])
                    elif table_name == 'categories':
                        writer.writerow(['id', 'name', 'description', 'weight', 'criteria', 'order', 'is_active', 'created_at'])
                    elif table_name == 'contestants':
                        writer.writerow(['id', 'number', 'name', 'division_id', 'photo_url', 'is_active', 'created_at'])
                    elif table_name == 'judges':
                        writer.writerow(['id', 'user_id', 'first_name', 'last_name', 'credentials', 'is_active', 'created_at'])
                    elif table_name == 'rounds':
                        writer.writerow(['id', 'name', 'description', 'round_number', 'top_n_advance', 'is_active', 'is_locked', 'is_completed', 'created_at'])
                    elif table_name == 'round_categories':
                        writer.writerow(['id', 'round_id', 'category_id', 'is_active', 'is_locked'])
                    elif table_name == 'round_participations':
                        writer.writerow(['id', 'round_id', 'contestant_id', 'advanced_from_previous', 'total_score', 'rank'])
                    elif table_name == 'scores':
                        writer.writerow(['id', 'judge_id', 'contestant_id', 'category_id', 'round_category_id', 'raw_score', 'weighted_score', 'criteria_scores', 'is_submitted', 'submitted_at', 'created_at', 'updated_at'])
                    elif table_name == 'audit_logs':
                        writer.writerow(['id', 'user_id', 'action', 'table_name', 'record_id', 'old_values', 'new_values', 'reason', 'created_at'])
                
                # Add to zip
                zipf.writestr(f'{table_name}.csv', output.getvalue())
            
            # Add metadata
            metadata = {
                'export_date': datetime.utcnow().isoformat(),
                'exported_by': current_user.username,
                'pageant_name': SystemSettings.get_setting('pageant_name', 'Unknown'),
                'version': '2.0',
                'tables_exported': [table[0] for table in tables],
                'record_counts': {table[0]: len(table[1]) for table in tables}
            }
            zipf.writestr('metadata.json', json.dumps(metadata, indent=2))
        
        # Read the file content
        with open(temp_file.name, 'rb') as f:
            content = f.read()
        
        # Clean up
        import os
        os.unlink(temp_file.name)
        
        # Create response
        response = make_response(content)
        response.headers['Content-Type'] = 'application/zip'
        filename = f"pageant_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
        response.headers['Content-Disposition'] = f'attachment; filename={filename}'
        
        return response
        
    except Exception as e:
        flash(f'Export failed: {str(e)}', 'error')
        return redirect(url_for('admin.database_management'))

@admin_bp.route('/database/import', methods=['POST'])
@login_required
@admin_required
def import_database():
    if 'file' not in request.files:
        flash('No file selected.', 'error')
        return redirect(url_for('admin.database_management'))
    
    file = request.files['file']
    if file.filename == '':
        flash('No file selected.', 'error')
        return redirect(url_for('admin.database_management'))
    
    if not file.filename.endswith('.zip'):
        flash('Please upload a ZIP file.', 'error')
        return redirect(url_for('admin.database_management'))
    
    try:
        # Save uploaded file temporarily
        temp_file = tempfile.NamedTemporaryFile(suffix='.zip', delete=False)
        file.save(temp_file.name)
        
        imported_tables = []
        id_mappings = {}  # Track old_id -> new_id mappings
        
        with zipfile.ZipFile(temp_file.name, 'r') as zipf:
            # Check if metadata exists
            try:
                metadata_content = zipf.read('metadata.json')
                metadata = json.loads(metadata_content)
                flash(f'Importing data from: {metadata.get("pageant_name", "Unknown")} (exported on {metadata.get("export_date", "Unknown")})', 'info')
            except:
                pass
            
            # Import in dependency order to maintain relationships
            
            # 1. Import settings first
            if 'settings.csv' in zipf.namelist():
                settings_content = zipf.read('settings.csv').decode('utf-8')
                settings_reader = csv.DictReader(io.StringIO(settings_content))
                
                for row in settings_reader:
                    if row['key']:  # Skip empty rows
                        SystemSettings.set_setting(
                            row['key'],
                            row['value'],
                            row.get('description', ''),
                            row.get('setting_type', 'text'),
                            row.get('is_public', 'False').lower() == 'true'
                        )
                imported_tables.append('settings')
            
            # 2. Import users (but skip admin users to avoid conflicts)
            if 'users.csv' in zipf.namelist():
                users_content = zipf.read('users.csv').decode('utf-8')
                users_reader = csv.DictReader(io.StringIO(users_content))
                id_mappings['users'] = {}
                
                for row in users_reader:
                    if row['username'] and row['role'] != 'admin':  # Skip admin users
                        if not User.query.filter_by(username=row['username']).first():
                            user = User(
                                username=row['username'],
                                email=row['email'],
                                password_hash=row['password_hash'],
                                role=row.get('role', 'judge'),
                                is_active=row.get('is_active', 'True').lower() == 'true'
                            )
                            db.session.add(user)
                            db.session.flush()  # Get the new ID
                            id_mappings['users'][int(row['id'])] = user.id
                imported_tables.append('users')
            
            # 3. Import divisions
            if 'divisions.csv' in zipf.namelist():
                divisions_content = zipf.read('divisions.csv').decode('utf-8')
                divisions_reader = csv.DictReader(io.StringIO(divisions_content))
                id_mappings['divisions'] = {}
                
                for row in divisions_reader:
                    if row['name']:  # Skip empty rows
                        existing = Division.query.filter_by(name=row['name'], is_active=True).first()
                        if not existing:
                            division = Division(
                                name=row['name'],
                                description=row.get('description', ''),
                                is_active=row.get('is_active', 'True').lower() == 'true'
                            )
                            db.session.add(division)
                            db.session.flush()
                            id_mappings['divisions'][int(row['id'])] = division.id
                        else:
                            # Update existing active division with imported data
                            existing.description = row.get('description', '')
                            existing.is_active = row.get('is_active', 'True').lower() == 'true'
                            id_mappings['divisions'][int(row['id'])] = existing.id
                imported_tables.append('divisions')
            
            # 4. Import categories
            if 'categories.csv' in zipf.namelist():
                categories_content = zipf.read('categories.csv').decode('utf-8')
                categories_reader = csv.DictReader(io.StringIO(categories_content))
                id_mappings['categories'] = {}
                
                for row in categories_reader:
                    if row['name']:  # Skip empty rows
                        existing = Category.query.filter_by(name=row['name'], is_active=True).first()
                        if not existing:
                            category = Category(
                                name=row['name'],
                                description=row.get('description', ''),
                                weight=float(row.get('weight', 1.0)),
                                criteria=row.get('criteria', ''),
                                order=int(row.get('order', 0)),
                                is_active=row.get('is_active', 'True').lower() == 'true'
                            )
                            db.session.add(category)
                            db.session.flush()
                            id_mappings['categories'][int(row['id'])] = category.id
                        else:
                            # Update existing active category with imported data
                            existing.description = row.get('description', '')
                            existing.weight = float(row.get('weight', 1.0))
                            existing.criteria = row.get('criteria', '')
                            existing.order = int(row.get('order', 0))
                            existing.is_active = row.get('is_active', 'True').lower() == 'true'
                            id_mappings['categories'][int(row['id'])] = existing.id
                imported_tables.append('categories')
            
            # 5. Import contestants
            if 'contestants.csv' in zipf.namelist():
                contestants_content = zipf.read('contestants.csv').decode('utf-8')
                contestants_reader = csv.DictReader(io.StringIO(contestants_content))
                id_mappings['contestants'] = {}
                
                for row in contestants_reader:
                    if row['name'] and row['division_id']:
                        division_id = id_mappings['divisions'].get(int(row['division_id']))
                        if division_id:
                            contestant = Contestant(
                                number=int(row['number']),
                                name=row['name'],
                                division_id=division_id,
                                photo_url=row.get('photo_url') if row.get('photo_url') else None,
                                is_active=row.get('is_active', 'True').lower() == 'true'
                            )
                            db.session.add(contestant)
                            db.session.flush()
                            id_mappings['contestants'][int(row['id'])] = contestant.id
                imported_tables.append('contestants')
            
            # 6. Import judges
            if 'judges.csv' in zipf.namelist():
                judges_content = zipf.read('judges.csv').decode('utf-8')
                judges_reader = csv.DictReader(io.StringIO(judges_content))
                id_mappings['judges'] = {}
                
                for row in judges_reader:
                    if row['user_id'] and row['first_name']:
                        user_id = id_mappings['users'].get(int(row['user_id']))
                        if user_id:
                            judge = Judge(
                                user_id=user_id,
                                first_name=row['first_name'],
                                last_name=row['last_name'],
                                credentials=row.get('credentials', ''),
                                is_active=row.get('is_active', 'True').lower() == 'true'
                            )
                            db.session.add(judge)
                            db.session.flush()
                            id_mappings['judges'][int(row['id'])] = judge.id
                imported_tables.append('judges')
            
            # 7. Import rounds
            if 'rounds.csv' in zipf.namelist():
                rounds_content = zipf.read('rounds.csv').decode('utf-8')
                rounds_reader = csv.DictReader(io.StringIO(rounds_content))
                id_mappings['rounds'] = {}
                
                for row in rounds_reader:
                    if row['name']:
                        round_obj = Round(
                            name=row['name'],
                            description=row.get('description', ''),
                            round_number=int(row['round_number']),
                            top_n_advance=int(row['top_n_advance']) if row.get('top_n_advance') else None,
                            is_active=row.get('is_active', 'False').lower() == 'true',
                            is_locked=row.get('is_locked', 'False').lower() == 'true',
                            is_completed=row.get('is_completed', 'False').lower() == 'true'
                        )
                        db.session.add(round_obj)
                        db.session.flush()
                        id_mappings['rounds'][int(row['id'])] = round_obj.id
                imported_tables.append('rounds')
            
            # 8. Import round_categories
            if 'round_categories.csv' in zipf.namelist():
                round_categories_content = zipf.read('round_categories.csv').decode('utf-8')
                round_categories_reader = csv.DictReader(io.StringIO(round_categories_content))
                id_mappings['round_categories'] = {}
                
                for row in round_categories_reader:
                    if row['round_id'] and row['category_id']:
                        round_id = id_mappings['rounds'].get(int(row['round_id']))
                        category_id = id_mappings['categories'].get(int(row['category_id']))
                        if round_id and category_id:
                            round_category = RoundCategory(
                                round_id=round_id,
                                category_id=category_id,
                                is_active=row.get('is_active', 'True').lower() == 'true',
                                is_locked=row.get('is_locked', 'False').lower() == 'true'
                            )
                            db.session.add(round_category)
                            db.session.flush()
                            id_mappings['round_categories'][int(row['id'])] = round_category.id
                imported_tables.append('round_categories')
            
            # 9. Import round_participations
            if 'round_participations.csv' in zipf.namelist():
                round_participations_content = zipf.read('round_participations.csv').decode('utf-8')
                round_participations_reader = csv.DictReader(io.StringIO(round_participations_content))
                
                for row in round_participations_reader:
                    if row['round_id'] and row['contestant_id']:
                        round_id = id_mappings['rounds'].get(int(row['round_id']))
                        contestant_id = id_mappings['contestants'].get(int(row['contestant_id']))
                        if round_id and contestant_id:
                            participation = RoundParticipation(
                                round_id=round_id,
                                contestant_id=contestant_id,
                                advanced_from_previous=row.get('advanced_from_previous', 'True').lower() == 'true',
                                total_score=float(row['total_score']) if row.get('total_score') else 0.0,
                                rank=int(row['rank']) if row.get('rank') else None
                            )
                            db.session.add(participation)
                imported_tables.append('round_participations')
            
            # 10. Import scores
            if 'scores.csv' in zipf.namelist():
                scores_content = zipf.read('scores.csv').decode('utf-8')
                scores_reader = csv.DictReader(io.StringIO(scores_content))
                
                for row in scores_reader:
                    if row['judge_id'] and row['contestant_id'] and row['round_category_id']:
                        judge_id = id_mappings['users'].get(int(row['judge_id']))
                        contestant_id = id_mappings['contestants'].get(int(row['contestant_id']))
                        category_id = id_mappings['categories'].get(int(row['category_id']))
                        round_category_id = id_mappings['round_categories'].get(int(row['round_category_id']))
                        
                        if judge_id and contestant_id and category_id and round_category_id:
                            score = Score(
                                judge_id=judge_id,
                                contestant_id=contestant_id,
                                category_id=category_id,
                                round_category_id=round_category_id,
                                raw_score=float(row['raw_score']),
                                weighted_score=float(row['weighted_score']),
                                criteria_scores=row.get('criteria_scores', ''),
                                is_submitted=row.get('is_submitted', 'False').lower() == 'true',
                                submitted_at=datetime.fromisoformat(row['submitted_at']) if row.get('submitted_at') else None
                            )
                            db.session.add(score)
                imported_tables.append('scores')
        
        db.session.commit()
        
        # Clean up
        import os
        os.unlink(temp_file.name)
        
        flash(f'Successfully imported: {", ".join(imported_tables)}', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Import failed: {str(e)}', 'error')
    
    return redirect(url_for('admin.database_management'))

@admin_bp.route('/database/reset', methods=['POST'])
@login_required
@admin_required
def reset_database():
    confirmation = request.form.get('confirmation')
    if confirmation != 'RESET DATABASE':
        flash('Invalid confirmation. Type "RESET DATABASE" to confirm.', 'error')
        return redirect(url_for('admin.database_management'))
    
    try:
        # Delete all data but keep structure
        Score.query.delete()
        RoundParticipation.query.delete()
        RoundCategory.query.delete()
        Round.query.delete()
        Judge.query.delete()
        Contestant.query.delete()
        Category.query.delete()
        Division.query.delete()
        
        # Keep admin users and core settings
        User.query.filter(User.role != 'admin').delete()
        AuditLog.query.delete()
        
        db.session.commit()
        flash('Database reset successfully. Admin users and core settings preserved.', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Database reset failed: {str(e)}', 'error')
    
    return redirect(url_for('admin.database_management'))
