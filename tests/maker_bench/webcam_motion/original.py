"""Save a picture when something moves in front of the webcam."""
import time

import cv2

MIN_AREA = 500
COOLDOWN_S = 2.0
THRESH = 25

cap = cv2.VideoCapture(0)
prev = None
last = 0.0
while True:
    ok, frame = cap.read()
    if not ok:
        break
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (21, 21), 0)
    if prev is None:
        prev = gray
        continue
    delta = cv2.absdiff(prev, gray)
    mask = cv2.threshold(delta, THRESH, 255, cv2.THRESH_BINARY)[1]
    prev = gray
    if cv2.countNonZero(mask) > MIN_AREA and time.time() - last > COOLDOWN_S:
        last = time.time()
        cv2.imwrite(f"motion_{int(last)}.jpg", frame)
        print("motion")
    cv2.imshow("webcam", frame)
    if cv2.waitKey(1) & 0xFF == ord("q"):
        break
cap.release()
cv2.destroyAllWindows()
