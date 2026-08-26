from django.test import TestCase
from django.urls import reverse
from django.contrib.auth.models import User

from rest_framework.test import APIClient
from customers.models import Customer
from inventory.models import Product
from orders.models import Order
class BrightMartOrderAPITests(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="maya@example.com",email="maya@example.com", password="TestPass123!")
        self.staff_user = User.objects.create_user(username="staff@brightmart.com",email="staff@brightmart.com",password="StaffPass123!",is_staff=True)
        # Seed scenario baselines matching the evaluation data model specifications
        self.customer = Customer.objects.create(
            user=self.user,
            customer_id="C-1001", name="Maya", email="maya@example.com", phone="+9591"
        )
        self.product = Product.objects.create(
            product_id="P-LAP-100", sku="BRIGHTBOOK-14", name="BrightBook 14 Laptop", price=899.00, available_stock=5
        )
        self.client.force_authenticate(user=self.user)
        self.create_url = reverse('order-list-create')

    def test_create_order_success_reduces_stock(self):
            """Verify successful order creation updates state and reduces stock counts (BR03, BR04)."""
            payload = {
                "customerId": "C-1001",
                "items": [{"product_id": "P-LAP-100", "quantity": 1}],
                "deliveryAddress": "25 Market Street"
            }
            response = self.client.post(self.create_url, payload, format='json')
            
            self.assertEqual(response.status_code, 201)
            self.assertEqual(response.data['status'], 'CONFIRMED')
            self.assertEqual(float(response.data['total_amount']), 899.00)
            
            # Enforce inventory rule check
            self.product.refresh_from_db()
            self.assertEqual(self.product.available_stock, 4)

    def test_create_order_insufficient_stock_fails(self):
        """Verify order requests exceeding stock metrics are blocked with a 409 conflict (BR03)."""
        payload = {
            "customerId": "C-1001",
            "items": [{"product_id": "P-LAP-100", "quantity": 6}],
            "deliveryAddress": "25 Market Street"
        }
        response = self.client.post(self.create_url, payload, format='json')
        self.assertEqual(response.status_code, 409)
        
        # Enforce that stock pool remains unaltered
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_stock, 5)

    def test_order_idempotent_cancellation(self):
        """Verify confirmed orders can restore inventory parameters accurately exactly once (BR08)."""
        # Create order manually via logic pipeline
        payload = {
            "customerId": "C-1001",
            "items": [{"product_id": "P-LAP-100", "quantity": 1}],
            "deliveryAddress": "25 Market Street"
        }
        create_res = self.client.post(self.create_url, payload, format='json')
        order_id = create_res.data['order_id']
        
        cancel_url = reverse('order-cancel', kwargs={'order_id': order_id})
        
        # Hit cancellation action threshold (1st Hit)
        response_1 = self.client.post(cancel_url, format='json')
        self.assertEqual(response_1.status_code, 200)
        self.assertEqual(response_1.data['status'], 'CANCELLED')
        
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_stock, 5) # Stock restored
        
        # Hit execution action thread again to check for multi-add protection (2nd Hit)
        response_2 = self.client.post(cancel_url, format='json')
        self.assertEqual(response_2.status_code, 200)
        
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_stock, 5) # Remains 5, no double inventory ballooning!

        self.product.refresh_from_db()
        self.assertEqual(
            self.product.available_stock, 5
        )  # Remains 5, no double inventory ballooning


    def test_create_order_zero_quantity_fails(self):
        """
        Verify that an order with zero quantity is rejected.
        BR01
        """
        payload = {
            "customerId": "C-1001",
            "items": [
                {
                    "product_id": "P-LAP-100",
                    "quantity": 0
                }
            ],
            "deliveryAddress": "25 Market Street"
        }

        response = self.client.post(
            self.create_url,
            payload,
            format="json"
        )

        self.assertEqual(response.status_code, 400)

        # Verify that stock remains unchanged
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_stock, 5)


    def test_create_order_negative_quantity_fails(self):
            """
            Verify that an order with a negative quantity is rejected.
            BR01
            """
            payload = {
                "customerId": "C-1001",
                "items": [
                    {
                        "product_id": "P-LAP-100",
                        "quantity": -1
                    }
                ],
                "deliveryAddress": "25 Market Street"
            }

            response = self.client.post(
                self.create_url,
                payload,
                format="json"
            )

            self.assertEqual(response.status_code, 400)

            self.product.refresh_from_db()
            self.assertEqual(self.product.available_stock, 5)


    def test_valid_status_transition_confirmed_to_processing(self):
        """
        Verify that an authorised staff user can move
        an order from CONFIRMED to PROCESSING.
        """

        # Maya creates a valid order.
        payload = {
            "customerId": "C-1001",
            "items": [
                {
                    "product_id": "P-LAP-100",
                    "quantity": 1
                }
            ],
            "deliveryAddress": "25 Market Street"
        }

        create_response = self.client.post(
            self.create_url,
            payload,
            format="json"
        )

        self.assertEqual(create_response.status_code, 201)
        self.assertEqual(
            create_response.data["status"],
            "CONFIRMED"
        )

        order_id = create_response.data["order_id"]

        status_url = f"/api/orders/{order_id}/status/"

        # Status updates are fulfilment/staff operations.
        self.client.force_authenticate(user=self.staff_user)

        status_response = self.client.patch(
            status_url,
            {
                "status": "PROCESSING"
            },
            format="json"
        )

        self.assertEqual(status_response.status_code, 200)
        self.assertEqual(
            status_response.data["status"],
            "PROCESSING"
        )

    def test_invalid_status_transition_delivered_to_processing(self):
        """
        Verify that an invalid status transition
        from DELIVERED back to PROCESSING is rejected.
        """

        # Maya creates a valid order.
        payload = {
            "customerId": "C-1001",
            "items": [
                {
                    "product_id": "P-LAP-100",
                    "quantity": 1
                }
            ],
            "deliveryAddress": "25 Market Street"
        }

        create_response = self.client.post(
            self.create_url,
            payload,
            format="json"
        )

        self.assertEqual(create_response.status_code, 201)

        order_id = create_response.data["order_id"]

        status_url = f"/api/orders/{order_id}/status/"

        # Status management is performed by an authorised staff user.
        self.client.force_authenticate(user=self.staff_user)

        # Move through the valid lifecycle first.
        for status in ["PROCESSING", "SHIPPED", "DELIVERED"]:
            response = self.client.patch(
                status_url,
                {"status": status},
                format="json"
            )

            self.assertEqual(response.status_code, 200)

        # Attempt an invalid backward transition:
        # DELIVERED -> PROCESSING
        invalid_response = self.client.patch(
            status_url,
            {
                "status": "PROCESSING"
            },
            format="json"
        )

        # The invalid transition should be rejected.
        self.assertEqual(invalid_response.status_code, 409)

    def test_cancellation_after_shipped_is_rejected(self):
        """
        Verify that an order cannot be cancelled
        after it has reached SHIPPED status.
        """

        # Maya creates a valid order.
        payload = {
            "customerId": "C-1001",
            "items": [
                {
                    "product_id": "P-LAP-100",
                    "quantity": 1
                }
            ],
            "deliveryAddress": "25 Market Street"
        }

        create_response = self.client.post(
            self.create_url,
            payload,
            format="json"
        )

        self.assertEqual(create_response.status_code, 201)

        order_id = create_response.data["order_id"]

        status_url = f"/api/orders/{order_id}/status/"

        # Authenticate as authorised staff user.
        self.client.force_authenticate(user=self.staff_user)

        # Move the order through valid states to SHIPPED.
        for status in ["PROCESSING", "SHIPPED"]:
            response = self.client.patch(
                status_url,
                {"status": status},
                format="json"
            )

            self.assertEqual(response.status_code, 200)

        # Switch back to Maya/customer.
        self.client.force_authenticate(user=self.user)

        cancel_url = reverse(
            "order-cancel",
            kwargs={"order_id": order_id}
        )

        # Attempt to cancel the shipped order.
        cancel_response = self.client.post(
            cancel_url,
            format="json"
        )

        # Cancellation after shipment should be rejected.
        self.assertEqual(cancel_response.status_code, 409)

        # Stock should remain reserved.
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_stock, 4)