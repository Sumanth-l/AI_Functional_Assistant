import re

EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def validate_registration(full_name, email, password):
    errors = {}
    if not isinstance(full_name, str) or not full_name.strip():
        errors["full_name"] = "Full name is required."
    elif len(full_name.strip()) > 120:
        errors["full_name"] = "Full name must be 120 characters or fewer."

    if not isinstance(email, str) or not EMAIL_PATTERN.fullmatch(email.strip()):
        errors["email"] = "Enter a valid email address."
    elif len(email.strip()) > 255:
        errors["email"] = "Email must be 255 characters or fewer."

    if not isinstance(password, str) or not 8 <= len(password) <= 128:
        errors["password"] = "Password must be between 8 and 128 characters."
    elif not all((re.search(r"[a-z]", password), re.search(r"[A-Z]", password), re.search(r"\d", password), re.search(r"[^A-Za-z0-9]", password))):
        errors["password"] = "Use at least one lowercase letter, uppercase letter, number, and symbol."

    return errors


def normalize_email(email):
    return email.strip().casefold()
