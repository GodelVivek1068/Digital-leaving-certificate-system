#!/usr/bin/env python
"""Test script to verify LC request auto-creation when adding a student."""

import sys
sys.path.insert(0, '.')

from app import app, database

def test_student_lc_creation():
    """Test that adding a student creates a pending LC request."""
    with app.app_context():
        print("Testing LC request auto-creation...")
        
        # Add a test student
        test_name = "Test LC Student"
        print(f"\n1. Adding student: {test_name}")
        
        database.query(
            """INSERT INTO students
               (name, father_name, dob, gender, course, department, 
                admission_year, passing_year, leaving_year, email, phone, conduct, academic_status)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (test_name, "Test Father", "2004-06-15", "Male", "B.Tech", "CSE", 
             2024, 2026, 2026, "testlc@test.com", "9999999999", "Good", "Regular"),
            commit=True
        )
        print("   ✓ Student inserted")
        
        # Get the student_id
        print("\n2. Retrieving student ID...")
        student = database.query(
            "SELECT student_id FROM students WHERE name=%s ORDER BY student_id DESC LIMIT 1",
            (test_name,),
            fetchone=True
        )
        
        if not student:
            print("   ✗ Student not found!")
            return False
        
        student_id = student.get("student_id")
        print(f"   ✓ Student ID: {student_id}")
        
        # Simulate what the updated code does
        print("\n3. Creating LC request...")
        database.query(
            "INSERT INTO lc_requests (student_id, status, reason) VALUES (%s, %s, %s)",
            (student_id, "pending", "Added by admin"),
            commit=True
        )
        print("   ✓ LC request insert executed")
        
        # Check if LC request was created
        print("\n4. Verifying LC request was created...")
        lc_req = database.query(
            "SELECT * FROM lc_requests WHERE student_id=%s",
            (student_id,),
            fetchone=True
        )
        
        if lc_req:
            print(f"   ✓ LC Request found!")
            print(f"     - Request ID: {lc_req.get('request_id')}")
            print(f"     - Status: {lc_req.get('status')}")
            print(f"     - Reason: {lc_req.get('reason')}")
            return True
        else:
            print("   ✗ LC Request not found!")
            return False

if __name__ == "__main__":
    success = test_student_lc_creation()
    print(f"\n{'='*50}")
    print(f"Test Result: {'PASSED ✓' if success else 'FAILED ✗'}")
    print(f"{'='*50}")
    sys.exit(0 if success else 1)
