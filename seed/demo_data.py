"""Sample records loaded by the marketplace database initializer."""

STUDENTS = [
    ("2026001", "Tynyshtyk Alis", "dana.omar@example.edu", "Information Systems", 2),
    ("2026002", "Medetkhan Aruzhan", "ayan.bek@example.edu", "Computer Science", 3),
    ("2026003", "Alkhan Yerdaulet", "amir.sadyk@example.edu", "Business Informatics", 1),
    ("2026004", "Tanirberdi Daulet", "aisha.nurlan@example.edu", "Information Systems", 2),
    ("2026005", "Sembayev Zharas", "dias.kairat@example.edu", "Computer Science", 4),
]
TEAM_STUDENT_NAMES = {student_number: full_name for student_number, full_name, *_ in STUDENTS}
CATEGORIES = [
    ("Electronics", "Small personal electronics and accessories"),
    ("Books and Study", "Textbooks, notes, and study supplies"),
    ("Dorm Essentials", "Useful furniture and accessories for student rooms"),
    ("Clothing and Bags", "Clothing, backpacks, and everyday carry items"),
]
PRODUCTS = [
    (1, 1, "Scientific Calculator", "Scientific calculator with protective cover.", 2500, "Good", "Available"),
    (1, 2, "Java Programming Textbook", "Introductory Java textbook with clean pages.", 3500, "Like New", "Available"),
    (2, 1, "Wireless Mouse", "Wireless mouse with USB receiver.", 5500, "Good", "Available"),
    (3, 3, "Desk Lamp", "Adjustable LED desk lamp for a study desk.", 6000, "Good", "Available"),
    (2, 4, "Campus Backpack", "Everyday backpack with laptop sleeve.", 4000, "Fair", "Sold"),
    (5, 3, "Laptop Stand", "Foldable aluminium laptop stand.", 7000, "New", "Removed"),
]
EXTRA_PRODUCTS = [
    ("2026004", "Electronics", "USB-C Hub", "Seven-port USB-C hub with HDMI and USB-A connections.", 8500, "Good"),
    ("2026005", "Electronics", "Bluetooth Headphones", "Over-ear wireless headphones with a charging cable.", 14500, "Like New"),
    ("2026003", "Electronics", "Mechanical Keyboard", "Compact mechanical keyboard with brown switches.", 18000, "Good"),
    ("2026001", "Electronics", "Portable SSD 500GB", "Portable solid-state drive with USB-C cable.", 22000, "Like New"),
    ("2026002", "Electronics", "Scientific Calculator FX-991", "Programmable-free scientific calculator for coursework.", 6500, "Good"),
    ("2026003", "Books and Study", "Discrete Mathematics Notes", "Printed lecture notes with a spiral binding.", 1800, "Good"),
    ("2026004", "Books and Study", "Academic English Workbook", "Workbook with a few completed exercises in pencil.", 2200, "Good"),
    ("2026005", "Books and Study", "Database Systems Textbook", "Database design textbook in excellent condition.", 5200, "Like New"),
    ("2026002", "Books and Study", "Graph Paper Notebook Set", "Set of three unused A4 graph-paper notebooks.", 1200, "New"),
    ("2026001", "Books and Study", "Computer Networks Handbook", "Student edition with highlighted reference sections.", 4300, "Fair"),
    ("2026005", "Dorm Essentials", "Desk Organiser", "Wooden desk organiser with compartments for stationery.", 2800, "Good"),
    ("2026001", "Dorm Essentials", "Electric Kettle 1.5L", "Compact electric kettle, cleaned and working.", 5500, "Good"),
    ("2026002", "Dorm Essentials", "LED Study Light", "Adjustable LED desk light with three brightness levels.", 3900, "Like New"),
    ("2026004", "Dorm Essentials", "Storage Box Set", "Two stackable storage boxes for a dorm room.", 3100, "Good"),
    ("2026003", "Dorm Essentials", "Foldable Laundry Basket", "Lightweight foldable laundry basket.", 1600, "Like New"),
    ("2026002", "Clothing and Bags", "Laptop Sleeve 15-inch", "Padded grey laptop sleeve with a front pocket.", 3000, "Good"),
    ("2026003", "Clothing and Bags", "Campus Tote Bag", "Canvas tote bag with reinforced handles.", 1400, "New"),
    ("2026004", "Clothing and Bags", "Winter Scarf", "Warm navy scarf, gently used and freshly cleaned.", 1900, "Good"),
    ("2026005", "Clothing and Bags", "Sports Backpack", "Lightweight backpack suitable for gym clothes and books.", 4600, "Fair"),
    ("2026001", "Clothing and Bags", "Rain Jacket", "Packable waterproof jacket, size M.", 7200, "Like New"),
]

SAMPLE_PURCHASE = (4, 5, 3800, "Cash", 0, 3800, 0)
