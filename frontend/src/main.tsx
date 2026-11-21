import { createRoot } from "react-dom/client";
import App from "./App";
import { RoomCameraProvider } from "./Room3D";
import "./styles.css";

createRoot(document.getElementById("root")!).render(<RoomCameraProvider><App /></RoomCameraProvider>);
