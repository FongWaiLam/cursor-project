import cv2
import numpy as np
import torch
from lwcc import LWCC
from PIL import Image
from torchvision import transforms


class DensityModel:
    def __init__(self, model_name: str = "DM-Count", model_weights: str = "SHB", resize_img: bool = True):
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.model_name = model_name
        self.model_weights = model_weights
        self.resize_img = resize_img
        self.model = LWCC.load_model(model_name=model_name, model_weights=model_weights)
        self.model.to(self.device)
        self.model.eval()
        self.transform = transforms.Compose(
            [
                transforms.ToTensor(),
                transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
            ]
        )

    def _preprocess(self, frame_rgb: np.ndarray) -> torch.Tensor:
        image = Image.fromarray(frame_rgb)

        if self.resize_img:
            long_side = max(image.size[0], image.size[1])
            factor = 1000 / long_side
            image = image.resize(
                (int(image.size[0] * factor), int(image.size[1] * factor)),
                Image.BILINEAR,
            )

        if self.model.get_name() == "SFANet":
            height = round(image.size[1] / 16) * 16
            width = round(image.size[0] / 16) * 16
            image = image.resize((width, height), Image.BILINEAR)

        tensor = self.transform(image).unsqueeze(0).to(self.device)
        return tensor

    def predict(self, frame_bgr: np.ndarray) -> tuple[np.ndarray, float]:
        """Run inference on a BGR frame. Returns (density_map, global_count)."""
        frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        tensor = self._preprocess(frame_rgb)

        with torch.no_grad():
            output = self.model(tensor)

        density_map = output[0, 0].detach().cpu().numpy().astype(np.float32)
        global_count = float(density_map.sum())

        height, width = frame_bgr.shape[:2]
        if density_map.shape != (height, width):
            resized = cv2.resize(
                density_map,
                (width, height),
                interpolation=cv2.INTER_LINEAR,
            )
            resized_sum = float(resized.sum())
            if resized_sum > 0:
                resized *= global_count / resized_sum
            density_map = resized.astype(np.float32)

        return density_map, global_count
