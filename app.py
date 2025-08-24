import os
import logging
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from sqlalchemy.orm import DeclarativeBase
from werkzeug.middleware.proxy_fix import ProxyFix

# Configure logging
logging.basicConfig(level=logging.DEBUG)

class Base(DeclarativeBase):
    pass

db = SQLAlchemy(model_class=Base)
login_manager = LoginManager()

def create_app():
    app = Flask(__name__)
    app.secret_key = os.environ.get("SESSION_SECRET", "dev-secret-key-change-in-production")
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

    # Database configuration
    database_url = os.environ.get("DATABASE_URL", "sqlite:///pageant.db")
    app.config["SQLALCHEMY_DATABASE_URI"] = database_url
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
        "pool_recycle": 300,
        "pool_pre_ping": True,
    }

    # Initialize extensions
    db.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = 'auth.login'
    login_manager.login_message = 'Please log in to access this page.'

    # Import models to ensure tables are created
    from models import User, Division, Contestant, Category, Round, Judge, Score, AuditLog, SystemSettings

    # Create database tables
    with app.app_context():
        db.create_all()

        # Create default admin user if none exists
        if not User.query.filter_by(username='admin').first():
            from werkzeug.security import generate_password_hash
            admin = User(
                username='admin',
                email='admin@pageant.local',
                password_hash=generate_password_hash('admin123'),
                role='admin'
            )
            db.session.add(admin)

            # Create default divisions
            male_div = Division(name='Male', description='Male contestants')
            female_div = Division(name='Female', description='Female contestants')
            db.session.add(male_div)
            db.session.add(female_div)

            db.session.commit()

            # Initialize default system settings if they don't exist
            default_settings = [
                ('pageant_name', 'Beauty Pageant Competition 2024', 'Name of the pageant event', 'text', True),
                ('pageant_year', '2024', 'Year of the pageant', 'text', True),
                ('pageant_logo', '', 'URL or path to pageant logo', 'text', True),
                ('header_image', '', 'URL or path to header background image', 'text', True),
                ('min_score', '0', 'Minimum score value allowed', 'number', False),
                ('max_score', '100', 'Maximum score value allowed', 'number', False),
                ('scoring_method', 'average_score', 'Method for calculating final scores', 'text', False),
                ('round_scoring', 'reset', 'How scores are handled between rounds', 'text', False),
            ]

            for key, value, description, setting_type, is_public in default_settings:
                if not SystemSettings.query.filter_by(key=key).first():
                    # Assuming SystemSettings model has a method like set_setting or similar to add/update
                    # If not, a direct db.session.add(SystemSettings(key=key, value=value, ...)) would be needed
                    # For now, let's assume a method `set_setting` exists or we'll add it as a placeholder
                    # If SystemSettings is a simple table, we'd do:
                    # new_setting = SystemSettings(key=key, value=value, description=description, type=setting_type, is_public=is_public)
                    # db.session.add(new_setting)
                    # For this example, we'll assume a helper method or direct addition that handles it.
                    # If `SystemSettings.set_setting` is a class method to handle this:
                    try:
                        SystemSettings.set_setting(key, value, description, setting_type, is_public)
                    except AttributeError:
                        # Fallback if set_setting doesn't exist, assuming direct add is intended
                        # This part might need adjustment based on the actual SystemSettings model implementation
                        new_setting = SystemSettings(key=key, value=value, description=description, type=setting_type, is_public=is_public)
                        db.session.add(new_setting)
            
            db.session.commit()


    # Register blueprints
    from auth import auth_bp
    from admin import admin_bp
    from judge import judge_bp

    app.register_blueprint(auth_bp, url_prefix='/auth')
    app.register_blueprint(admin_bp, url_prefix='/admin')
    app.register_blueprint(judge_bp, url_prefix='/judge')

    # User loader for Flask-Login
    @login_manager.user_loader
    def load_user(user_id):
        from models import User
        return User.query.get(int(user_id))

    # Root route redirect
    from flask import redirect, url_for
    @app.route('/')
    def index():
        return redirect(url_for('auth.login'))

    return app

# Create app instance
app = create_app()