import os
from PIL import Image, ImageDraw

# 1. Создаём папку static, если её нет
os.makedirs('static', exist_ok=True)

# 2. Создаём картинку 64x64
img = Image.new('RGBA', (64, 64), (0, 0, 0, 0))
draw = ImageDraw.Draw(img)

# 3. Фон — синий скруглённый квадрат
draw.rounded_rectangle([0, 0, 63, 63], radius=14, fill=(102, 126, 234))

# 4. Рисуем "цепочку" (иконку ссылки) из двух перекрывающихся колец
draw.ellipse([8, 22, 38, 42], outline=(255, 255, 255), width=4)
draw.ellipse([26, 22, 56, 42], outline=(255, 255, 255), width=4)

# 5. Сохраняем в нескольких размерах (ICO поддерживает их все)
img.save('static/favicon.ico', format='ICO', sizes=[(16, 16), (32, 32), (64, 64)])

# 6. Печатаем ASCII-текст (без смайликов!)
print("[OK] favicon.ico создан в папке static/")