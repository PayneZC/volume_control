from PIL import Image, ImageDraw

icon_sizes = [16, 32, 48, 64, 128, 256]

for size in icon_sizes:
    img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    padding = size // 8
    rect_size = size - padding * 2
    draw.rounded_rectangle(
        [padding, padding, padding + rect_size, padding + rect_size],
        radius=rect_size // 6,
        fill=(66, 165, 245)
    )
    
    center_x = size // 2
    center_y = size // 2
    bar_width = size // 12
    bar_gap = size // 20
    
    bars = [
        (center_x - bar_width * 2 - bar_gap * 2, center_y - size // 4, center_x - bar_width * 2 - bar_gap, center_y + size // 4),
        (center_x - bar_width - bar_gap, center_y - size // 6, center_x - bar_width, center_y + size // 6),
        (center_x, center_y - size // 3, center_x + bar_width, center_y + size // 3),
        (center_x + bar_width + bar_gap, center_y - size // 5, center_x + bar_width * 2 + bar_gap, center_y + size // 5),
        (center_x + bar_width * 2 + bar_gap * 2, center_y - size // 8, center_x + bar_width * 3 + bar_gap * 2, center_y + size // 8),
    ]
    
    for bar in bars:
        draw.rectangle(bar, fill=(255, 255, 255))
    
    if size == 256:
        img.save('app_256.png')

icons = []
for size in icon_sizes:
    img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    padding = size // 8
    rect_size = size - padding * 2
    draw.rounded_rectangle(
        [padding, padding, padding + rect_size, padding + rect_size],
        radius=rect_size // 6,
        fill=(66, 165, 245)
    )
    
    center_x = size // 2
    center_y = size // 2
    bar_width = size // 12
    bar_gap = size // 20
    
    bars = [
        (center_x - bar_width * 2 - bar_gap * 2, center_y - size // 4, center_x - bar_width * 2 - bar_gap, center_y + size // 4),
        (center_x - bar_width - bar_gap, center_y - size // 6, center_x - bar_width, center_y + size // 6),
        (center_x, center_y - size // 3, center_x + bar_width, center_y + size // 3),
        (center_x + bar_width + bar_gap, center_y - size // 5, center_x + bar_width * 2 + bar_gap, center_y + size // 5),
        (center_x + bar_width * 2 + bar_gap * 2, center_y - size // 8, center_x + bar_width * 3 + bar_gap * 2, center_y + size // 8),
    ]
    
    for bar in bars:
        draw.rectangle(bar, fill=(255, 255, 255))
    
    icons.append(img)

icons[0].save('app.ico', format='ICO', sizes=[(s, s) for s in icon_sizes])
print("Icon created successfully")