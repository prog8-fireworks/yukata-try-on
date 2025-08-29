# main.py (元のテスト用コード)
from virtual_tryon import VirtualTryOnAPI

if __name__ == "__main__":
    # 最小限の使用例
    api = VirtualTryOnAPI()
    
    results = api.try_on(
        person_image_path="./images/person.png",
        product_image_path="./images/dress.png",
        output_dir="./results",
        # APIパラメータ
        sample_count=4,              
        base_steps=32,               
        add_watermark=False,         
        seed=42,                    
        output_mime_type="image/png", 
    )

    print("生成完了しました")