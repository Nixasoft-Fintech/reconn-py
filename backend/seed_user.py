from getpass import getpass

from app.database.connection import SessionLocal
from app.db_models.user import User
from app.core.security import hash_password


def seed_user():
    mobile_number = input("Enter mobile number: ")
    password = getpass("Enter password: ")

    with SessionLocal.begin() as db:
        existing_user = (
            db.query(User).filter(User.mobile_number == mobile_number).first()
        )

        if existing_user:
            print("User already exists!")
            return

        user = User(
            mobile_number=mobile_number,
            hashed_password=hash_password(password),
            role="customer",
        )

        db.add(user)

    print("User created successfully!")


if __name__ == "__main__":
    seed_user()
