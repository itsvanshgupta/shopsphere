"""Seeds sample products into MySQL on startup when the products table is empty."""

from sqlalchemy.orm import Session

from models import Product

SAMPLE_PRODUCTS = [
    # Electronics (5)
    {
        "name": "Wireless Noise-Canceling Headphones",
        "description": "Over-ear Bluetooth headphones with 30-hour battery life and active noise cancellation.",
        "category": "Electronics",
        "price": 149.99,
        "stock": 35,
        "image_url": "https://example.com/images/headphones.jpg",
    },
    {
        "name": "Mechanical Gaming Keyboard",
        "description": "Compact 75% tactile mechanical keyboard with customizable white backlight.",
        "category": "Electronics",
        "price": 89.50,
        "stock": 40,
        "image_url": "https://example.com/images/keyboard.jpg",
    },
    {
        "name": "USB-C 7-in-1 Hub",
        "description": "Aluminum multiport adapter with 4K HDMI, USB 3.0 ports, and SD card reader.",
        "category": "Electronics",
        "price": 34.99,
        "stock": 60,
        "image_url": "https://example.com/images/usbc-hub.jpg",
    },
    {
        "name": "Portable SSD 1TB",
        "description": "Pocket-sized solid state drive with fast USB 3.2 Gen 2 file transfers.",
        "category": "Electronics",
        "price": 109.00,
        "stock": 25,
        "image_url": "https://example.com/images/ssd-1tb.jpg",
    },
    {
        "name": "Smart Fitness Watch",
        "description": "Water-resistant fitness tracker with heart rate monitor and GPS.",
        "category": "Electronics",
        "price": 129.95,
        "stock": 28,
        "image_url": "https://example.com/images/smartwatch.jpg",
    },
    # Fashion (5)
    {
        "name": "Classic Cotton Crewneck T-Shirt",
        "description": "Soft 100% organic cotton everyday t-shirt in a relaxed fit.",
        "category": "Fashion",
        "price": 24.00,
        "stock": 100,
        "image_url": "https://example.com/images/tshirt.jpg",
    },
    {
        "name": "Slim-Fit Denim Jacket",
        "description": "Mid-wash stretch denim jacket with chest pockets and metal buttons.",
        "category": "Fashion",
        "price": 68.00,
        "stock": 30,
        "image_url": "https://example.com/images/denim-jacket.jpg",
    },
    {
        "name": "Running Sneakers",
        "description": "Lightweight breathable mesh running shoes with cushioned foam sole.",
        "category": "Fashion",
        "price": 79.99,
        "stock": 45,
        "image_url": "https://example.com/images/sneakers.jpg",
    },
    {
        "name": "Canvas Everyday Backpack",
        "description": "Durable water-repellent backpack with padded 15-inch laptop sleeve.",
        "category": "Fashion",
        "price": 54.50,
        "stock": 50,
        "image_url": "https://example.com/images/backpack.jpg",
    },
    {
        "name": "Polarized Aviator Sunglasses",
        "description": "Lightweight metal frame sunglasses with UV400 polarized lenses.",
        "category": "Fashion",
        "price": 39.00,
        "stock": 65,
        "image_url": "https://example.com/images/sunglasses.jpg",
    },
    # Home (5)
    {
        "name": "Stainless Steel Electric Kettle",
        "description": "1.7L rapid-boil electric kettle with automatic shut-off protection.",
        "category": "Home",
        "price": 44.99,
        "stock": 40,
        "image_url": "https://example.com/images/kettle.jpg",
    },
    {
        "name": "Ceramic Pour-Over Coffee Dripper",
        "description": "Hand-glazed ceramic coffee dripper set for clean, rich morning brews.",
        "category": "Home",
        "price": 29.50,
        "stock": 55,
        "image_url": "https://example.com/images/coffee-dripper.jpg",
    },
    {
        "name": "LED Desk Lamp with Dimmer",
        "description": "Adjustable eye-care desk lamp with three color temperature modes.",
        "category": "Home",
        "price": 36.00,
        "stock": 48,
        "image_url": "https://example.com/images/table-lamp.jpg",
    },
    {
        "name": "Bamboo Cutting Board Set",
        "description": "Set of three durable, knife-friendly bamboo kitchen cutting boards.",
        "category": "Home",
        "price": 27.99,
        "stock": 70,
        "image_url": "https://example.com/images/cutting-board.jpg",
    },
    {
        "name": "Microfiber Throw Blanket",
        "description": "Ultra-soft all-season throw blanket for couch or bedroom.",
        "category": "Home",
        "price": 32.00,
        "stock": 60,
        "image_url": "https://example.com/images/throw-blanket.jpg",
    },
    # Books (5)
    {
        "name": "Designing Data-Intensive Applications",
        "description": "Practical guide to building reliable, scalable, and maintainable data systems.",
        "category": "Books",
        "price": 45.00,
        "stock": 30,
        "image_url": "https://example.com/images/ddia-book.jpg",
    },
    {
        "name": "Clean Architecture",
        "description": "Guide to software structure, modular design, and maintainable codebases.",
        "category": "Books",
        "price": 38.50,
        "stock": 25,
        "image_url": "https://example.com/images/clean-arch-book.jpg",
    },
    {
        "name": "Python Crash Course",
        "description": "Hands-on, project-based introduction to programming with Python.",
        "category": "Books",
        "price": 34.00,
        "stock": 50,
        "image_url": "https://example.com/images/python-book.jpg",
    },
    {
        "name": "System Design Interview",
        "description": "Step-by-step framework and worked examples for distributed system interviews.",
        "category": "Books",
        "price": 39.99,
        "stock": 42,
        "image_url": "https://example.com/images/system-design-book.jpg",
    },
    {
        "name": "Atomic Habits",
        "description": "Practical strategies for forming good habits and breaking bad ones.",
        "category": "Books",
        "price": 18.99,
        "stock": 80,
        "image_url": "https://example.com/images/atomic-habits-book.jpg",
    },
]


def seed_products(db: Session) -> None:
    """Insert sample products only if the products table is currently empty."""
    existing_count = db.query(Product).count()
    if existing_count > 0:
        return

    products = [Product(**item) for item in SAMPLE_PRODUCTS]
    db.add_all(products)
    db.commit()
