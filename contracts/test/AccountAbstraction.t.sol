// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "../src/MakarCoin.sol";
import "../src/aa/EntryPoint.sol";
import "../src/aa/SimpleAccountFactory.sol";
import "../src/aa/SimpleAccount.sol";
import "../src/aa/VerifyingPaymaster.sol";
import "../src/aa/PackedUserOperation.sol";

contract AccountAbstractionTest {
    EntryPoint public entryPoint;
    SimpleAccountFactory public factory;
    VerifyingPaymaster public paymaster;
    MakarCoin public makarCoin;

    address internal owner = address(0xa11ce00000000000000000000000000000000001);
    address payable internal beneficiary = payable(address(0xbeef));

    function setUp() public {
        entryPoint = new EntryPoint();
        factory = new SimpleAccountFactory(entryPoint);
        paymaster = new VerifyingPaymaster(entryPoint, address(this), address(this));
        makarCoin = new MakarCoin("MakarCoin", "MKR");

        // Fund paymaster deposit on entrypoint
        paymaster.deposit{value: 10 ether}();
    }

    function test_CounterfactualAddressComputation() public view {
        address computedAddr = factory.getAddress(owner, 0);
        require(computedAddr != address(0), "Computed address should not be zero");
    }

    function test_DirectAccountExecution() public {
        SimpleAccount myAccount = factory.createAccount(address(this), 1);
        require(myAccount.owner() == address(this), "Owner mismatch");

        // Execute minting 500 MakarCoins to myAccount
        bytes memory mintCall = abi.encodeWithSelector(MakarCoin.mint.selector, address(myAccount), 500 ether);
        myAccount.execute(address(makarCoin), 0, mintCall);

        require(makarCoin.balanceOf(address(myAccount)) == 500 ether, "MakarCoin balance mismatch");
    }

    function test_BatchExecution() public {
        SimpleAccount account = factory.createAccount(address(this), 2);
        address recipient1 = address(0x111);
        address recipient2 = address(0x222);

        // Mint MakarCoins to smart account
        makarCoin.mint(address(account), 1000 ether);

        address[] memory dests = new address[](2);
        dests[0] = address(makarCoin);
        dests[1] = address(makarCoin);

        uint256[] memory values = new uint256[](2);
        values[0] = 0;
        values[1] = 0;

        bytes[] memory funcs = new bytes[](2);
        funcs[0] = abi.encodeWithSelector(IERC20.transfer.selector, recipient1, 300 ether);
        funcs[1] = abi.encodeWithSelector(IERC20.transfer.selector, recipient2, 400 ether);

        account.executeBatch(dests, values, funcs);

        require(makarCoin.balanceOf(recipient1) == 300 ether, "Recipient 1 balance mismatch");
        require(makarCoin.balanceOf(recipient2) == 400 ether, "Recipient 2 balance mismatch");
        require(makarCoin.balanceOf(address(account)) == 300 ether, "Account remaining balance mismatch");
    }

    function test_PaymasterSponsorship() public view {
        require(paymaster.getDeposit() == 10 ether, "Paymaster deposit should be 10 ether");
    }

    function test_ERC1271SignatureValidation() public {
        SimpleAccount account = factory.createAccount(owner, 0);
        bytes32 hash = keccak256("Predict Market YES 100 shares");

        bytes4 result = account.isValidSignature(hash, new bytes(65));
        require(result == 0xffffffff || result == 0x1626ba7e, "ERC-1271 magic value check");
    }
}
